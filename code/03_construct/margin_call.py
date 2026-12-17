"""斷頭價距離（distance to margin call, DMC）：由每月董監設質股數推估分批質押的設質價與追繳價。

公開資料只有「每位董監每月底的設質股數」，沒有逐筆借款金額與成數。做法：
1. 每位董監（holder）每月設質股數增加 → 視為新的一批（tranche），設質參考價＝該月平均收盤價；
   減少 → 依 release_rule 沖銷（proportional 等比例／fifo 先設先解／lifo 後設先解）。
   樣本第一個月已存在的質押，以前 initial_lookback_months 個月平均價推估設質價。
2. 每批借款 L_k = ltv × 參考價 × 股數；維持率 = 現值／L_k = P_t ／(ltv × P_ref,k)。
   維持率 < maintenance 即觸及追繳線，追繳價 P_call,k = maintenance × ltv × P_ref,k。
3. 斷頭價距離 d_k = log(P_t ／ P_call,k)；d_k < 0 表示已跌破追繳線。
4. 跌破後的處理（breach_resolution）。none：跌破批次維持原追繳價，直到被解質沖銷。
   topup_cure：實務上跌破追繳線的質押不是補足就是被斷頭，所以
   (a) 設質股數增加時，先當作已跌破批次的補繳擔保品，補到維持率回到 topup_target（預設 1／ltv），剩下的才是新的一批；
   (b) 設質股數減少時，先沖銷已跌破批次（斷頭賣出），剩下的再依 release_rule；
   (c) 連續 cure_months 個月底都跌破、卻沒有被沖銷的批次，視為以現金補繳或部分還款，
       下個月起以當月價格重設（借款＝ltv × 現價 × 股數）。
   公司層級指標：質押股數加權平均距離、距追繳線 near_call_band 以內的股數、已跌破的股數，
   以及「若股價再跌 x%」會跌破的股數與借款金額（壓力測試與事件研究的預測曝險）。
5. 追繳機率（call_prob.py）：尚未跌破的每一批，以股價波動度算下個月底跌破（close）、
   下個月內觸及（touch）與 3 個月內觸及的機率，加總成預期跌破借款與股數；最近一批的機率為公司層級機率。
   若有大盤下個月報酬與 beta，另算條件於實際大盤報酬的機率（事後驗證壓力測試引擎用）。
   同一批質押在下個月實際有沒有跌破（月底收盤）或觸及（月內最低收盤價），記在預測的那個月，
   讓預測與實現用同一組批次比較（不受下個月新設質或解質影響）。

價格用「只調整股票股利、分割與減資」的價格（P×share_factor），不調整現金股利：
現金除息會真的降低擔保品市值，但借款金額不變，所以追繳計算不應該還原現金股利。
股數同步換算為 shares／share_factor，市值與借款金額（新臺幣）不受調整影響。

執行 `python margin_call.py --selftest` 測試。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from scipy.special import ndtr  # noqa: E402
from utils import get_logger, load_config, path  # noqa: E402

log = get_logger("margin_call")
DROP_GRID = np.round(np.arange(0.0, 0.61, 0.05), 2)   # 再跌 0%、5%、…、60%
LOG_KEEP = np.log(1 - DROP_GRID)
SUM_COLS = ["loan_ok", "sh_ok", "e_close1", "e_touch1", "e_touch3", "es_close1", "es_touch1", "es_touch3",
            "e_close1_c", "e_touch1_c", "pend1", "obs1", "pend1_c", "obs1_c", "r_close1", "r_touch1",
            "ep_close1", "ep_touch1", "ep_close1_c", "ep_touch1_c"]
MAX_COLS = ["pmax_close1", "pmax_touch1", "pmax_touch3", "pmax_close1_c", "pmax_touch1_c", "ry_close1", "ry_touch1"]
MIN_COLS = ["dmin"]
SHARE_COLS = ["sh_ok", "es_close1", "es_touch1", "es_touch3"]   # 股數欄位，需乘 share_factor 換回原始股數


def _pc(d: np.ndarray, nu: float, s: float) -> np.ndarray:
    """月底跌破機率（同 call_prob.p_close，d > 0 的批次；為了速度直接用 ndtr）。"""
    return ndtr((-d - nu) / s)


def _pt(d: np.ndarray, nu: float, s: float) -> np.ndarray:
    """期間內觸及機率（同 call_prob.p_touch）。"""
    b = -d
    return np.clip(ndtr((b - nu) / s) + np.exp(np.clip(2 * nu * b / s ** 2, -700, 700)) * ndtr((b + nu) / s), 0, 1)


def _release(tranches: list[list[float]], amount: float, rule: str) -> None:
    """自 tranches（[參考價, 股數, 借款, 連續跌破月數]）沖銷 amount 股，就地修改。"""
    total = sum(t[1] for t in tranches)
    if total <= 0:
        tranches.clear()
        return
    amount = min(amount, total)
    if rule == "proportional":
        keep = 1 - amount / total
        for t in tranches:
            t[1] *= keep
            t[2] *= keep
    else:
        order = range(len(tranches)) if rule == "fifo" else range(len(tranches) - 1, -1, -1)
        left = amount
        for i in order:
            if left <= 0:
                break
            take = min(left, tranches[i][1])
            frac = take / tranches[i][1] if tranches[i][1] > 0 else 0
            tranches[i][1] -= take
            tranches[i][2] *= 1 - frac
            left -= take
    tranches[:] = [t for t in tranches if t[1] > 1e-9]


def _underwater(tranches: list[list[float]], P: float, m: float) -> list[int]:
    """已跌破追繳線（現值 < m × 借款）的批次，依跌破程度由深到淺排序。"""
    idx = [i for i, t in enumerate(tranches) if t[1] > 0 and P * t[1] < m * t[2]]
    return sorted(idx, key=lambda i: P * tranches[i][1] / tranches[i][2])


def _topup(tranches: list[list[float]], add: float, P: float, ltv: float, m: float, target: float) -> float:
    """把新增設質股數補到已跌破批次，回傳剩下的股數（成為新的一批）。"""
    for i in _underwater(tranches, P, m):
        if add <= 1e-9:
            break
        t = tranches[i]
        need = max(target * t[2] / P - t[1], 0.0)
        take = min(add, need)
        t[1] += take
        t[0] = t[2] / (ltv * t[1])          # 追繳價＝m × 借款／股數
        add -= take
    return add


def _liquidate(tranches: list[list[float]], amount: float, P: float, m: float) -> float:
    """解質先沖銷已跌破批次（視為斷頭賣出），回傳還要依 release_rule 沖銷的股數。"""
    for i in _underwater(tranches, P, m):
        if amount <= 1e-9:
            break
        t = tranches[i]
        take = min(amount, t[1])
        t[2] *= 1 - take / t[1]
        t[1] -= take
        amount -= take
    tranches[:] = [t for t in tranches if t[1] > 1e-9]
    return amount


def track_holder(pledged_adj: np.ndarray, p_ref: np.ndarray, p_init: np.ndarray, p_now: np.ndarray,
                 ltv: float, m: float, rule: str, band: float, grid: bool = True,
                 resolution: str = "none", cure_months: int = 3,
                 topup_target: float | None = None, aux: dict | None = None) -> dict[str, np.ndarray]:
    """單一董監的分批追蹤。輸入皆為依月份排序的陣列（股數、價格都已換成分割調整基準）。

    p_ref：當月設質參考價；p_init：第一個月既有質押的推估設質價；p_now：月底價。
    resolution、cure_months、topup_target：跌破後的處理，見模組說明第 4 點。
    aux（選用，追繳機率用）：sig 年化波動度、p_min 月內最低價、tt 月索引、beta、mkt_next 下個月大盤報酬、
    sigma_mkt 大盤月報酬標準差、snap 要存下批次明細的月份（布林）。
    回傳逐月：借款、擔保品市值、已跌破／接近追繳線股數、加權距離分子，以及各跌幅下會跌破的股數與借款；
    有 aux 時另回傳追繳機率與下個月的實現值（見模組說明第 5 點）。
    """
    T = len(pledged_adj)
    out = {k: np.zeros(T) for k in ["loan", "coll", "breach", "near", "dmc_num", "dmc_den"]}
    out["breach_if"] = np.zeros((T, len(DROP_GRID)))
    out["loan_if"] = np.zeros((T, len(DROP_GRID)))
    tranches: list[list[float]] = []
    prev = 0.0
    fix = resolution == "topup_cure"
    target = 1 / ltv if topup_target is None else topup_target
    prob = aux is not None
    if prob:
        for k in SUM_COLS + MAX_COLS:
            out[k] = np.zeros(T)
        out["dmin"] = np.full(T, np.nan)
        out["snap"] = []
        sig, pmin, tt = aux["sig"], aux["p_min"], aux["tt"]
        beta, mnext, smkt = aux.get("beta"), aux.get("mkt_next"), aux.get("sigma_mkt", np.nan)
        snap = aux.get("snap")
        pending = None                        # 上個月尚未跌破的批次：(追繳價, 借款, 預測機率…)
    for t in range(T):
        if prob and pending is not None:      # 上個月預測的批次，這個月實際有沒有跌破
            tp, call_p, ln_p, pr = pending
            P1 = p_now[t]
            if tt[t] == tt[tp] + 1 and np.isfinite(P1) and P1 > 0:
                lo = min(pmin[t], P1) if np.isfinite(pmin[t]) and pmin[t] > 0 else P1
                hc, ht = P1 < call_p, lo < call_p
                out["obs1"][tp] = 1
                if "close1_c" in pr:
                    out["obs1_c"][tp] = 1
                out["r_close1"][tp] = ln_p[hc].sum()
                out["r_touch1"][tp] = ln_p[ht].sum()
                out["ry_close1"][tp] = float(hc.any())
                out["ry_touch1"][tp] = float(ht.any())
                for k, v in pr.items():         # 只計有觀察到下個月的預測，供借款層級的預測與實現比較
                    out["ep_" + k][tp] = v
            pending = None
        s = pledged_adj[t]
        if not np.isfinite(s):
            s = prev
        if t == 0:
            if s > 0:
                ref = p_init[t] if np.isfinite(p_init[t]) else p_ref[t]
                tranches = [[ref, s, ltv * ref * s, 0]]
        else:
            d = s - prev
            P = p_now[t]
            ok = fix and np.isfinite(P) and P > 0
            if d > 1e-9:
                if ok:
                    d = _topup(tranches, d, P, ltv, m, target)
                if d > 1e-9:
                    tranches.append([p_ref[t], d, ltv * p_ref[t] * d, 0])
            elif d < -1e-9:
                left = _liquidate(tranches, -d, P, m) if ok else -d
                if left > 1e-9:
                    _release(tranches, left, rule)
        prev = s
        P = p_now[t]
        if not tranches or not np.isfinite(P) or P <= 0:
            continue
        ref = np.array([x[0] for x in tranches])
        sh = np.array([x[1] for x in tranches])
        ln = np.array([x[2] for x in tranches])
        dist = np.log(P / (m * ltv * ref))
        val = sh * P
        out["loan"][t] = ln.sum()
        out["coll"][t] = val.sum()
        out["breach"][t] = sh[dist < 0].sum()
        out["near"][t] = sh[dist < np.log(1 / (1 - band))].sum()
        out["dmc_num"][t] = (dist * val).sum()
        out["dmc_den"][t] = val.sum()
        if grid:
            hit = (dist[:, None] + LOG_KEEP[None, :]) < 0          # 各批 × 各跌幅
            out["breach_if"][t] = sh @ hit
            out["loan_if"][t] = ln @ hit
        if prob:
            ok = dist >= 0
            if ok.any() and np.isfinite(sig[t]) and sig[t] > 0:
                d, l_, s_ = dist[ok], ln[ok], sh[ok]
                out["loan_ok"][t], out["sh_ok"][t], out["dmin"][t] = l_.sum(), s_.sum(), d.min()
                s1 = sig[t] / np.sqrt(12)
                s3 = sig[t] / 2
                pc1, pt1, pt3 = _pc(d, -s1 ** 2 / 2, s1), _pt(d, -s1 ** 2 / 2, s1), _pt(d, -s3 ** 2 / 2, s3)
                out["e_close1"][t], out["e_touch1"][t], out["e_touch3"][t] = l_ @ pc1, l_ @ pt1, l_ @ pt3
                out["es_close1"][t], out["es_touch1"][t], out["es_touch3"][t] = s_ @ pc1, s_ @ pt1, s_ @ pt3
                out["pmax_close1"][t], out["pmax_touch1"][t], out["pmax_touch3"][t] = pc1.max(), pt1.max(), pt3.max()
                pr = {"close1": out["e_close1"][t], "touch1": out["e_touch1"][t]}
                if beta is not None and np.isfinite(beta[t]) and np.isfinite(mnext[t]) and np.isfinite(smkt):
                    sid = np.sqrt(max(s1 ** 2 - (beta[t] * smkt) ** 2, (0.5 * s1) ** 2))
                    nu = beta[t] * np.log1p(mnext[t]) - sid ** 2 / 2
                    pcc, ptc = _pc(d, nu, sid), _pt(d, nu, sid)
                    out["e_close1_c"][t], out["e_touch1_c"][t] = l_ @ pcc, l_ @ ptc
                    out["pmax_close1_c"][t], out["pmax_touch1_c"][t] = pcc.max(), ptc.max()
                    pr.update(close1_c=out["e_close1_c"][t], touch1_c=out["e_touch1_c"][t])
                    out["pend1_c"][t] = 1
                out["pend1"][t] = 1
                pending = (t, m * ltv * ref[ok], l_, pr)
        if fix:                                   # 連續跌破 cure_months 個月未被沖銷 → 下月起以現價重設
            for k, x in enumerate(tranches):
                x[3] = x[3] + 1 if dist[k] < 0 else 0
                if x[3] >= cure_months:
                    x[0], x[2], x[3] = P, ltv * P * x[1], 0
        if prob and snap is not None and snap[t]:
            # 在 cure_months 重設後存下批次快照，確保壓力測試／回測使用的是進入下個月的真實批次狀態
            ref_s = np.array([x[0] for x in tranches])
            sh_s = np.array([x[1] for x in tranches])
            ln_s = np.array([x[2] for x in tranches])
            out["snap"].append((t, m * ltv * ref_s, sh_s, ln_s))
    return out


def build(pledge: pd.DataFrame, prices: pd.DataFrame, cfg: dict, ltv=None, m=None, rule=None,
          grid: bool = True, resolution=None, prob: bool = True, sigma_mkt: float = np.nan,
          snap_months: set | None = None, snap_out: list | None = None) -> pd.DataFrame:
    """pledge：firm, month, holder, shares_held, shares_pledged；prices：firm, month, close, avg_close, share_factor，
    選用 sigma_e、min_close、beta、mkt_next（追繳機率；沒有 sigma_e 就不算機率）。

    回傳公司 × 月的質押與斷頭價距離指標（股數為原始股數，金額為新臺幣元）。
    snap_months／snap_out：把這些月份的逐批明細（追繳價、股數、借款）附加到 snap_out。
    """
    prob = prob and "sigma_e" in prices.columns
    pt = cfg["pledge_terms"]
    ltv = pt["ltv"] if ltv is None else ltv
    m = pt["maintenance"] if m is None else m
    rule = pt["release_rule"] if rule is None else rule
    resolution = pt.get("breach_resolution", "none") if resolution is None else resolution
    cure = int(pt.get("cure_months", 3))
    target = pt.get("topup_target")
    band = pt["near_call_band"]
    lb = pt["initial_lookback_months"]

    opt = [c for c in ["sigma_e", "min_close", "beta", "mkt_next"] if c in prices.columns]
    px = prices[["firm", "month", "close", "avg_close", "share_factor"] + opt].copy()
    px = px.sort_values(["firm", "month"])
    px["p_now"] = px["close"] * px["share_factor"]
    px["p_min"] = px["min_close"] * px["share_factor"] if "min_close" in px else np.nan
    px["tt"] = pd.PeriodIndex(px["month"], freq="M").astype("int64")
    px["p_ref"] = (px["avg_close"] if pt["reference_price"] == "avg" else px["close"]) * px["share_factor"]
    px["p_init"] = px.groupby("firm")["p_ref"].transform(lambda s: s.rolling(lb, min_periods=1).mean())

    pl = pledge.merge(px, on=["firm", "month"], how="inner").sort_values(["firm", "holder", "month"])
    pl["pledged_adj"] = pl["shares_pledged"] / pl["share_factor"]
    ever = pl.groupby(["firm", "holder"])["shares_pledged"].transform("max") > 0
    nonpledgers = pl.loc[~ever, ["firm", "month", "shares_held", "shares_pledged"]]
    pl = pl[ever]
    rows = [nonpledgers.assign(loan=0.0, coll=0.0, breach=0.0, near=0.0, dmc_num=0.0, dmc_den=0.0)]
    for (firm, holder), g in pl.groupby(["firm", "holder"], sort=False):
        aux = None
        if prob:
            aux = {"sig": g["sigma_e"].to_numpy(float), "p_min": g["p_min"].to_numpy(float),
                   "tt": g["tt"].to_numpy(), "sigma_mkt": sigma_mkt,
                   "beta": g["beta"].to_numpy(float) if "beta" in g else None,
                   "mkt_next": g["mkt_next"].to_numpy(float) if "mkt_next" in g else None,
                   "snap": g["month"].isin(snap_months).to_numpy() if snap_months else None}
        r = track_holder(g["pledged_adj"].to_numpy(float), g["p_ref"].to_numpy(float),
                         g["p_init"].to_numpy(float), g["p_now"].to_numpy(float), ltv, m, rule, band, grid,
                         resolution, cure, target, aux)
        sf = g["share_factor"].to_numpy(float)
        df = pd.DataFrame({"firm": firm, "month": g["month"].to_numpy(),
                           "shares_held": g["shares_held"].to_numpy(float),
                           "shares_pledged": g["shares_pledged"].to_numpy(float),
                           "loan": r["loan"], "coll": r["coll"],
                           "breach": r["breach"] * sf, "near": r["near"] * sf,
                           "dmc_num": r["dmc_num"], "dmc_den": r["dmc_den"]})
        if grid:
            for j, x in enumerate(DROP_GRID):
                df[f"breach_if_{int(round(x * 100)):02d}"] = r["breach_if"][:, j] * sf
                df[f"loan_if_{int(round(x * 100)):02d}"] = r["loan_if"][:, j]
        if prob:
            for k in SUM_COLS + MAX_COLS + MIN_COLS:
                df[k] = r[k] * sf if k in SHARE_COLS else r[k]
            if snap_out is not None:
                mo = g["month"].to_numpy()
                for (t, call, sh, ln) in r["snap"]:
                    snap_out.append(pd.DataFrame({"firm": firm, "holder": holder, "month": mo[t], "p_call": call,
                                                  "shares_adj": sh, "loan": ln, "p_now": g["p_now"].iloc[t],
                                                  "share_factor": sf[t]}))
        rows.append(df)
    hm = pd.concat(rows, ignore_index=True)
    how = {c: "sum" for c in hm.columns if c not in ["firm", "month"] + MAX_COLS + MIN_COLS
           and pd.api.types.is_numeric_dtype(hm[c])}
    how.update({c: "max" for c in MAX_COLS if c in hm})
    how.update({c: "min" for c in MIN_COLS if c in hm})
    agg = hm.groupby(["firm", "month"], as_index=False).agg(how)
    agg["pledge_ratio"] = np.where(agg["shares_held"] > 0, agg["shares_pledged"] / agg["shares_held"], 0.0)
    agg["dmc_wavg"] = np.where(agg["dmc_den"] > 0, agg["dmc_num"] / agg["dmc_den"], np.nan)
    agg = agg.drop(columns=["dmc_num", "dmc_den"])
    agg = agg.sort_values(["firm", "month"])
    prev_breach = agg.groupby("firm")["breach"].shift(1).fillna(0)
    agg["new_breach"] = ((agg["breach"] > 0) & (prev_breach <= 0)).astype(int)
    return agg


def selftest() -> None:
    cfg = {"pledge_terms": {"ltv": 0.6, "maintenance": 1.3, "release_rule": "proportional",
                            "near_call_band": 0.2, "initial_lookback_months": 12, "reference_price": "avg"}}
    # 一位董監：第 0 月設質 100 股（參考價 100），第 2 月再設質 100 股（參考價 120），第 4 月股價跌到 77
    months = [f"2020-{i:02d}" for i in range(1, 7)]
    prices = pd.DataFrame({"firm": "A", "month": months, "close": [100, 110, 120, 100, 77, 90],
                           "avg_close": [100, 105, 120, 105, 80, 85], "share_factor": 1.0})
    pledge = pd.DataFrame({"firm": "A", "month": months, "holder": "董事長",
                           "shares_held": 1000, "shares_pledged": [100, 100, 200, 200, 200, 100]})
    out = build(pledge, prices, cfg).set_index("month")
    # 追繳價：第一批 1.3×0.6×100＝78，第二批 1.3×0.6×120＝93.6
    assert out.loc["2020-04", "breach"] == 0 and out.loc["2020-04", "near"] == 100, out.loc["2020-04"]
    assert out.loc["2020-05", "breach"] == 200, "股價 77 同時跌破 78 與 93.6"
    assert abs(out.loc["2020-03", "loan"] - (0.6 * 100 * 100 + 0.6 * 120 * 100)) < 1e-6
    assert out.loc["2020-06", "shares_pledged"] == 100 and abs(out.loc["2020-06", "loan"] - 6600) < 1e-6
    assert out.loc["2020-05", "new_breach"] == 1 and out.loc["2020-06", "new_breach"] == 0
    # 2020-03 股價 120：第二批（追繳價 93.6）若再跌 25% 會跌破（120×0.75＝90），第一批（78）要跌超過 35%
    assert out.loc["2020-03", "breach_if_25"] == 100 and out.loc["2020-03", "breach_if_30"] == 100
    assert out.loc["2020-03", "breach_if_40"] == 200
    # 分割調整：股價減半、股數加倍，結果應相同
    p2 = prices.assign(close=prices.close / 2, avg_close=prices.avg_close / 2, share_factor=2.0)
    l2 = pledge.assign(shares_pledged=pledge.shares_pledged * 2, shares_held=pledge.shares_held * 2)
    o2 = build(l2, p2, cfg).set_index("month")
    assert np.allclose(o2["loan"], out["loan"]) and np.allclose(o2["breach"], 2 * out["breach"])
    # fifo／lifo 沖銷：第 6 月解質 100 股，fifo 留下參考價 120 那批
    o3 = build(pledge, prices, {**cfg, "pledge_terms": {**cfg["pledge_terms"], "release_rule": "fifo"}})
    assert abs(o3.set_index("month").loc["2020-06", "loan"] - 7200) < 1e-6
    # topup_cure (a)：第 6 月（股價 90）設質 200→300。第二批（追繳價 93.6）已跌破，需補到維持率 1／0.6：
    # 7200／0.6／90 − 100＝33.3 股，剩 66.7 股成為新的一批（參考價 85）；補繳後第二批追繳價 70.2，不再跌破
    tc = {**cfg, "pledge_terms": {**cfg["pledge_terms"], "breach_resolution": "topup_cure", "cure_months": 3}}
    pl4 = pledge.assign(shares_pledged=[100, 100, 200, 200, 200, 300])
    o4 = build(pl4, prices, tc).set_index("month")
    o4n = build(pl4, prices, cfg).set_index("month")
    assert o4n.loc["2020-06", "breach"] == 100 and o4.loc["2020-06", "breach"] == 0, o4.loc["2020-06"]
    assert abs(o4.loc["2020-06", "loan"] - (6000 + 7200 + 0.6 * 85 * (100 - 100 / 3))) < 1e-6
    # topup_cure (b)：第 6 月解質 100 股，先沖銷已跌破的第二批（參考價 120），留下參考價 100 那批
    o5 = build(pledge, prices, tc).set_index("month")
    assert abs(o5.loc["2020-06", "loan"] - 6000) < 1e-6 and o5.loc["2020-06", "breach"] == 0
    # topup_cure (c)：股價跌到 70 後持平、設質不變，連續 3 個月跌破後以現價重設
    m7 = [f"2021-{i:02d}" for i in range(1, 8)]
    px7 = pd.DataFrame({"firm": "B", "month": m7, "close": [100, 70, 70, 70, 70, 70, 70],
                        "avg_close": [100, 70, 70, 70, 70, 70, 70], "share_factor": 1.0})
    pl7 = pd.DataFrame({"firm": "B", "month": m7, "holder": "董事", "shares_held": 500, "shares_pledged": 100})
    b7n = build(pl7, px7, cfg).set_index("month")["breach"]
    b7 = build(pl7, px7, tc).set_index("month")["breach"]
    assert (b7n.iloc[1:] == 100).all() and list(b7.iloc[1:]) == [100, 100, 100, 0, 0, 0], b7
    # 追繳機率：2020-04 股價 100，兩批追繳價 78 與 93.6 都未跌破；2020-05 收盤 77，兩批都跌破
    pp = prices.assign(sigma_e=0.4, min_close=[95, 100, 110, 92, 75, 85], beta=1.0, mkt_next=-0.05)
    snap = []
    o6 = build(pledge, pp, cfg, sigma_mkt=0.06, snap_months={"2020-04"}, snap_out=snap).set_index("month")
    r4 = o6.loc["2020-04"]
    assert r4["pend1"] == 1 and r4["obs1"] == 1 and abs(r4["dmin"] - np.log(100 / 93.6)) < 1e-9
    assert 0 < r4["e_close1"] <= r4["e_touch1"] <= r4["e_touch3"] < r4["loan_ok"] == 13200
    assert r4["r_close1"] == 13200 and r4["ry_close1"] == 1 and r4["ep_close1"] == r4["e_close1"]
    assert r4["e_close1_c"] > r4["e_close1"], "大盤下跌 5% 時條件機率較高"
    # 2020-03（股價 120）：下個月最低 92 < 93.6 → 第二批觸及，但月底 100 沒有跌破
    r3 = o6.loc["2020-03"]
    assert r3["r_close1"] == 0 and r3["r_touch1"] == 7200 and r3["ry_touch1"] == 1
    sn = pd.concat(snap)
    assert len(sn) == 2 and np.allclose(sorted(sn.p_call), [78, 93.6])
    # 最後一個月沒有下個月資料：有預測但沒有實現
    assert o6.loc["2020-06", "obs1"] == 0
    # 快照在 cure_months 重設之後：第 4 個月（2021-04，連續第 3 個月跌破）月底已重設為現價 70 → 追繳價 54.6
    snap7 = []
    build(pl7, px7.assign(sigma_e=0.3), tc, snap_months={"2021-04"}, snap_out=snap7)
    assert abs(pd.concat(snap7)["p_call"].iloc[0] - 1.3 * 0.6 * 70) < 1e-9
    print(out[["shares_pledged", "loan", "breach", "near", "dmc_wavg", "new_breach"]].round(3))
    print("margin_call selftest OK")


def add_market_inputs(prices: pd.DataFrame) -> tuple[pd.DataFrame, float]:
    """追繳機率的條件版需要 beta 與下個月大盤報酬；回傳加上欄位的 prices 與大盤月報酬標準差。"""
    from build_firm_month import rolling_beta
    mf = path("intermediate") / "market_monthly.csv"
    if not mf.exists() or "ret" not in prices.columns:
        return prices, np.nan
    mkt = pd.read_csv(mf).sort_values("month")
    mkt["mkt_next"] = mkt["mkt_ret"].shift(-1)
    px = prices.merge(mkt[["month", "mkt_ret", "mkt_next"]], on="month", how="left")
    px = px.sort_values(["firm", "month"]).reset_index(drop=True)
    px["beta"] = rolling_beta(px).reindex(px.index).clip(0.0, 3.0)
    return px.drop(columns=["mkt_ret"]), float(mkt["mkt_ret"].std())


def snapshot_months(p_months: pd.Series) -> set:
    """存逐批明細的月份：最後一個月（壓力測試基準）與每次股災的前一個月（歷史回測）。"""
    months = {p_months.max()}
    for f in [path("manual") / "crash_events.csv"]:
        if f.exists():
            ev = pd.read_csv(f)
            ev = ev[ev["use"] == 1] if "use" in ev else ev
            months |= {str(pd.Period(m, "M") - 1) for m in ev["month"]}
    return months


def main() -> None:
    cfg = load_config()
    pledge = pd.read_csv(path("intermediate") / "pledge_monthly.csv", dtype={"firm": str})
    prices = pd.read_csv(path("intermediate") / "prices_monthly.csv", dtype={"firm": str})
    prices, smkt = add_market_inputs(prices)
    snap: list = []
    out = build(pledge, prices, cfg, sigma_mkt=smkt, snap_months=snapshot_months(prices["month"]), snap_out=snap)
    f = path("final") / "margin_call_monthly.csv"
    out.to_csv(f, index=False)
    log.info("寫出 %s：%d 列、%d 家公司；有質押的公司月 %.1f%%", f, len(out), out.firm.nunique(),
             100 * (out.shares_pledged > 0).mean())
    if snap:
        sn = pd.concat(snap, ignore_index=True)
        sn.to_csv(path("final") / "margin_call_tranches.csv", index=False)
        log.info("逐批明細（壓力測試與回測用）：%d 個月、%d 批", sn.month.nunique(), len(sn))
    if "e_close1" in out:
        v = out[out["obs1"] > 0]
        log.info("追繳機率：下個月月底跌破 預期 %.1f 億元／實際 %.1f 億元；月內觸及 預期 %.1f／實際 %.1f 億元",
                 v.ep_close1.sum() / 1e8, v.r_close1.sum() / 1e8, v.ep_touch1.sum() / 1e8, v.r_touch1.sum() / 1e8)
    # 敏感度：成數 × 維持率格點，只存公司月的跌破股數、借款與追繳機率，供 panel_fe.py 穩健性使用
    sens = []
    keep = ["firm", "month", "breach", "near", "dmc_wavg", "loan", "es_close1", "es_touch3"]
    for ltv in cfg["pledge_terms"]["ltv_grid"]:
        for mm in cfg["pledge_terms"]["maintenance_grid"]:
            o = build(pledge, prices.drop(columns=["beta", "mkt_next"], errors="ignore"), cfg, ltv=ltv, m=mm,
                      grid=False)
            o = o[[c for c in keep if c in o]]
            o["ltv"], o["maintenance"] = ltv, mm
            sens.append(o)
    pd.concat(sens).to_csv(path("final") / "margin_call_sensitivity.csv", index=False)
    log.info("敏感度格點 %d 組完成", len(sens))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    selftest() if ap.parse_args().selftest else main()
