"""每月 Merton 違約距離（Bharath and Shumway 2008 的 naive 版）。

DD = [ln((E+F)/F) + (μ − σ_V²/2)T] / (σ_V √T)，PD = N(−DD)
σ_V = E/(E+F)·σ_E + F/(E+F)·(0.05 + 0.25·σ_E)
E：月底股票市值；F：短期負債 + 0.5 × 長期負債（取該月已公告的最近一季財報）；
σ_E：過去 250 個交易日的年化報酬標準差；μ：過去 12 個月股票報酬（Bharath–Shumway），
取不到時用無風險利率。財報公告落後依 config 的 report_lag_months。

輸入：data/intermediate/prices_monthly.csv、financials_quarterly.csv、market_monthly.csv
輸出：data/final/dd_monthly.csv
執行 `python merton_dd.py --selftest` 測試。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import get_logger, index_to_month, load_config, month_index, path  # noqa: E402

log = get_logger("merton_dd")


def naive_dd(E, F, sigma_E, mu, T: float = 1.0):
    E, F, sigma_E, mu = (np.asarray(x, float) for x in (E, F, sigma_E, mu))
    V = E + F
    sigma_V = E / V * sigma_E + F / V * (0.05 + 0.25 * sigma_E)
    dd = (np.log(V / F) + (mu - 0.5 * sigma_V**2) * T) / (sigma_V * np.sqrt(T))
    return dd, norm.cdf(-dd)


def available_month(quarter: pd.Series, lags: dict) -> np.ndarray:
    """'2020Q1' → 公告可得月份的整數索引。"""
    q = pd.PeriodIndex(quarter.astype(str), freq="Q")
    end_m = (q.year - 2000) * 12 + q.quarter * 3 - 1
    lag = np.array([lags[f"Q{k}"] for k in q.quarter])
    return np.asarray(end_m + lag)


def attach_financials(panel: pd.DataFrame, fin: pd.DataFrame, lags: dict) -> pd.DataFrame:
    """把每個公司月對到當時已公告的最近一季財報（merge_asof，不偷看未來）。"""
    fin = fin.copy()
    fin["avail_t"] = available_month(fin["quarter"], lags)
    fin = fin.sort_values("avail_t")
    panel = panel.copy()
    panel["t"] = month_index(panel["month"])
    panel = panel.sort_values("t")
    out = pd.merge_asof(panel, fin.drop(columns=["quarter"]).rename(columns={"avail_t": "fin_t"}),
                        left_on="t", right_on="fin_t", by="firm", direction="backward",
                        tolerance=15)   # 超過 15 個月沒有新財報就視為缺值
    return out.sort_values(["firm", "t"]).reset_index(drop=True)


def build(prices: pd.DataFrame, fin: pd.DataFrame, mkt: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    mc = cfg["merton"]
    pc = ["firm", "month", "close", "ret", "sigma_e"] + (["shares_out"] if "shares_out" in prices else [])
    p = prices[pc].rename(columns={"shares_out": "shares_out_m"}).sort_values(["firm", "month"])
    p["ret_12m"] = p.groupby("firm")["ret"].transform(
        lambda r: np.exp(np.log1p(r).rolling(12, min_periods=10).sum()) - 1)
    p = p.merge(mkt[["month", "rf"]], on="month", how="left")
    d = attach_financials(p, fin, mc["report_lag_months"])
    if "shares_out_m" in d:      # 有月底流通股數（TEJ 日股價）時優先使用，避免季報股數在除權、減資後落後
        d["shares_out"] = d["shares_out_m"].where(d["shares_out_m"] > 0, d.get("shares_out"))
    d["E"] = d["close"] * d["shares_out"] / 1000.0          # 新臺幣千元
    d["F"] = d["current_liab"] + 0.5 * d["noncurrent_liab"]
    if mc.get("drift", "past_return") == "rf":
        mu = d["rf"]
    else:
        mu = d["ret_12m"].where(d["ret_12m"].notna(), d["rf"])
    ok = (d["E"] > 0) & (d["F"] > 0) & (d["sigma_e"] > 0)
    dd, pdf = naive_dd(d.loc[ok, "E"], d.loc[ok, "F"], d.loc[ok, "sigma_e"], mu[ok], mc["T"])
    d["dd"], d["pd_merton"] = np.nan, np.nan
    d.loc[ok, "dd"], d.loc[ok, "pd_merton"] = dd, pdf
    d["month"] = [index_to_month(t) for t in d["t"]]
    keep = ["firm", "month", "E", "F", "sigma_e", "ret_12m", "dd", "pd_merton", "shares_out", "total_assets",
            "total_liab", "equity", "net_income_ttm", "cash", "current_liab", "noncurrent_liab"]
    return d[[c for c in keep if c in d.columns]]


def selftest() -> None:
    dd, pd_ = naive_dd(E=[1000, 300], F=[200, 900], sigma_E=[0.25, 0.60], mu=[0.05, 0.05])
    print("DD:", np.round(dd, 3), " PD:", np.round(pd_, 4))
    assert dd[0] > dd[1] and pd_[0] < pd_[1]
    # 財報可得月份：2020Q1 → 2020-05；2020Q4 → 2021-03
    am = available_month(pd.Series(["2020Q1", "2020Q4"]), {"Q1": 2, "Q2": 2, "Q3": 2, "Q4": 3})
    assert [index_to_month(x) for x in am] == ["2020-05", "2021-03"], am
    # 不偷看：2020-04 只能用 2019Q4 的負債
    fin = pd.DataFrame({"firm": "A", "quarter": ["2019Q4", "2020Q1"], "current_liab": [100, 999],
                        "noncurrent_liab": [0, 0], "shares_out": [1e6, 1e6]})
    pan = pd.DataFrame({"firm": "A", "month": ["2020-04", "2020-05"]})
    a = attach_financials(pan, fin, {"Q1": 2, "Q2": 2, "Q3": 2, "Q4": 3})
    assert list(a["current_liab"]) == [100, 999], a
    print("merton_dd selftest OK")


def main() -> None:
    cfg = load_config()
    prices = pd.read_csv(path("intermediate") / "prices_monthly.csv", dtype={"firm": str})
    fin = pd.read_csv(path("intermediate") / "financials_quarterly.csv", dtype={"firm": str})
    mkt = pd.read_csv(path("intermediate") / "market_monthly.csv")
    out = build(prices, fin, mkt, cfg)
    f = path("final") / "dd_monthly.csv"
    out.to_csv(f, index=False)
    log.info("寫出 %s：%d 列；DD 有值 %.1f%%；DD 中位數 %.2f", f, len(out), 100 * out.dd.notna().mean(),
             out.dd.median())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    selftest() if ap.parse_args().selftest else main()
