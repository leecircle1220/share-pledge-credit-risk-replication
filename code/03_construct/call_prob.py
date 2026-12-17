"""追繳機率模型：把每批質押的斷頭價距離換成「未來 h 個月跌破追繳線的機率」。

設 X_h = log(P_{t+h}／P_t) 服從平均 ν、標準差 s 的常態（幾何布朗運動在 h 個月內的報酬），
一批質押的斷頭價距離 d = log(P_t／P_call)（d > 0 表示尚未跌破），跌破的對數門檻 b = −d。

- 月底跌破（close）：P(X_h < b) = N((b − ν)／s)。
- 期間內觸及（touch，首次通過機率）：
      P(min_{u≤h} X_u ≤ b) = N((b − ν)／s) + exp(2νb／s²) · N((b + ν)／s)，b < 0。
  追繳是以每日收盤價判斷，所以 touch 比 close 更接近實務；月資料能驗證的是 close，
  日資料的月內最低價（min_close）能驗證 touch。

參數：
- 無條件（事前）：s = σ_E √(h／12)，ν = −s²／2（期望簡單報酬為 0），σ_E 為過去 250 個交易日的年化波動度。
- 條件於大盤報酬 r_M（壓力測試與事後驗證）：X = β·log(1 + r_M) + ε，ε 的標準差
  s_id = √max(s² − β²·s_M², (floor·s)²)，平均 −s_id²／2；s_M 為大盤月報酬標準差 × √h。

公司層級：預期跌破借款 Σ_k L_k·p_k、預期跌破股數 Σ_k S_k·p_k；最近一批的機率 max_k p_k
（同一公司各批質押面對同一股價，最近追繳線的那一批最先跌破）。

執行 `python call_prob.py --selftest` 測試。
"""
from __future__ import annotations

import argparse

import numpy as np
from scipy.stats import norm


def p_close(d, nu, s):
    """月底對數報酬低於 −d 的機率。d、nu、s 可為陣列（自動廣播）。"""
    d, nu, s = np.broadcast_arrays(np.asarray(d, float), np.asarray(nu, float), np.asarray(s, float))
    out = np.full(d.shape, np.nan)
    ok = np.isfinite(d) & np.isfinite(nu) & np.isfinite(s) & (s > 0)
    out[ok] = norm.cdf((-d[ok] - nu[ok]) / s[ok])
    out[ok & (d <= 0)] = 1.0
    return out


def p_touch(d, nu, s):
    """期間內對數價格曾低於 −d 的機率（布朗運動首次通過）。"""
    d, nu, s = np.broadcast_arrays(np.asarray(d, float), np.asarray(nu, float), np.asarray(s, float))
    out = np.full(d.shape, np.nan)
    ok = np.isfinite(d) & np.isfinite(nu) & np.isfinite(s) & (s > 0)
    b, v, ss = -d[ok], nu[ok], s[ok]
    with np.errstate(over="ignore", invalid="ignore"):
        second = np.exp(np.clip(2 * v * b / ss ** 2, -700, 700)) * norm.cdf((b + v) / ss)
    out[ok] = np.clip(norm.cdf((b - v) / ss) + np.nan_to_num(second), 0, 1)
    out[ok & (d <= 0)] = 1.0
    return out


def uncond(sigma_annual, h: int = 1):
    """事前參數：回傳 (ν, s)。"""
    s = np.asarray(sigma_annual, float) * np.sqrt(h / 12)
    return -s ** 2 / 2, s


def cond(sigma_annual, beta, mkt_ret, sigma_mkt_month: float, h: int = 1, floor: float = 0.5):
    """條件於大盤 h 個月報酬 mkt_ret 的參數：回傳 (ν, s_id)。"""
    s = np.asarray(sigma_annual, float) * np.sqrt(h / 12)
    b = np.asarray(beta, float)
    sm = sigma_mkt_month * np.sqrt(h)
    s_id = np.sqrt(np.maximum(s ** 2 - (b * sm) ** 2, (floor * s) ** 2))
    return b * np.log1p(np.asarray(mkt_ret, float)) - s_id ** 2 / 2, s_id


def selftest() -> None:
    rng = np.random.default_rng(0)
    s, nu = 0.12, -0.12 ** 2 / 2
    n, steps = 40000, 250
    z = rng.standard_normal((n, steps)) * s / np.sqrt(steps) + nu / steps
    path = np.cumsum(z, axis=1)
    for d in [0.02, 0.10, 0.25]:
        mc_close = (path[:, -1] < -d).mean()
        mc_touch = (path.min(axis=1) < -d).mean()
        assert abs(p_close(d, nu, s) - mc_close) < 0.01, (d, p_close(d, nu, s), mc_close)
        # 離散路徑會略低估連續時間的觸及機率
        assert -0.005 < p_touch(d, nu, s) - mc_touch < 0.03, (d, p_touch(d, nu, s), mc_touch)
    assert p_close(-0.1, nu, s) == 1 and p_touch(0.0, nu, s) == 1
    assert np.all(p_touch(np.array([0.05, 0.2]), nu, s) >= p_close(np.array([0.05, 0.2]), nu, s))
    v, sid = cond(0.4, 1.0, -0.2, 0.06)
    assert sid < 0.4 / np.sqrt(12) and v < np.log(0.8) * 0.99
    print("call_prob selftest OK：close／touch 與蒙地卡羅一致")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.parse_args()
    selftest()
