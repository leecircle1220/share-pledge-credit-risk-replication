"""RQ2 衝擊放大：股災時，接近斷頭的公司違約距離是否惡化更多（堆疊事件研究）。

1. 股災事件：優先讀 data/manual/crash_events.csv（month, label, use）；沒有就由加權指數自動偵測
   （自前 6 個月高點回落超過 15% 的回檔段，事件月＝高點之後單月跌幅最大的月份），
   偵測結果一律寫到 output/tables/crash_events_detected.csv，供與人工清單對照。
2. 曝險在事件前一月衡量：
   near_call_shout  ：距追繳線 20% 以內的質押股數／流通股數（主設定）
   pledge_shout     ：質押股數／流通股數（只看「質押多」，不看「離斷頭多近」）
   pred_breach_shout：用事件前的分批設質價、公司 beta 與實際市場跌幅，預測會跌破追繳線的股數／流通股數
                      （曝險的變異來自過去何時、在什麼價位設質，與股災當下公司基本面無關）
3. 主設定另控制 質押比率 × 事件時間，β_k 衡量「同樣質押多少，但離斷頭較近」的額外效果。
4. 兩種設計：
   crash_only：只用真實股災的堆疊事件研究（描述性；事前係數會反映「曝險是過去股價下跌形成的」選擇效果）；
   ddd       ：真實股災 vs 假事件（股災前 13 個月、窗口在股災前結束）的三重差分，主要結果。
              Δ_k 衡量「同樣曝險的公司，遇到股災比平常多惡化多少」，選擇效果在真假事件中相同而被扣除。
5. 配對版（crash_only_matched、ddd_matched，config crashes.match_bins）：「接近斷頭」是過去股價下跌形成的，
   曝險高的公司在事件前走勢本來就不同。配對版在事件前一月把公司依「事件前 1–6 個月報酬」「事件前 7–12 個月報酬」
   「市值」分位分格，時間固定效果改為「格 × 月 × 事件」，只比較事件前走勢與規模相近、但離斷頭遠近不同的公司。
輸出：output/tables/event_study_path.csv、event_study_pooled.csv（design 欄區分兩種設計）
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from estimators import stacked_ddd, stacked_event_study  # noqa: E402
from utils import get_logger, index_to_month, load_config, month_index, path  # noqa: E402

log = get_logger("crash_es")


def detect_crashes(mkt: pd.DataFrame, cc: dict) -> pd.DataFrame:
    m = mkt.sort_values("month").reset_index(drop=True)
    if "mkt_close" not in m:
        m["mkt_close"] = np.exp(np.log1p(m["mkt_ret"]).cumsum())
    peak = m["mkt_close"].rolling(cc["detect_lookback"] + 1, min_periods=1).max()
    dd = m["mkt_close"] / peak - 1
    out, last = [], -10**9
    ret = m["mkt_close"].pct_change().to_numpy()
    for i in np.where(dd < cc["detect_drawdown"])[0]:
        lo = max(0, i - cc["detect_lookback"])
        pk = lo + int(np.argmax(m["mkt_close"].iloc[lo:i + 1].to_numpy()))
        E = pk + 1 + int(np.argmin(ret[pk + 1:i + 1]))      # 高點之後跌最多的那個月
        if E - last >= cc["min_gap_months"]:
            trough = m["mkt_close"].iloc[E:E + 6].min()
            out.append({"month": m["month"].iloc[E], "peak_month": m["month"].iloc[pk],
                        "drawdown_6m": trough / m["mkt_close"].iloc[pk] - 1, "label": "自動偵測", "use": 1})
            last = E
    return pd.DataFrame(out)


def predicted_breach(base: pd.DataFrame, mkt_drop: float) -> pd.Series:
    """以公司 beta × 市場跌幅推算股價跌幅，在「再跌 x% 會跌破」的格點上線性內插。"""
    cols = sorted([c for c in base.columns if c.startswith("pbr_")], key=lambda c: int(c[4:]))
    grid = np.array([int(c[4:]) / 100 for c in cols])
    drop = np.clip(base["beta"].fillna(1.0).to_numpy() * mkt_drop, 0, grid.max())
    M = base[cols].to_numpy(float)
    j = np.clip(np.searchsorted(grid, drop) - 1, 0, len(grid) - 2)
    w = (drop - grid[j]) / (grid[j + 1] - grid[j])
    val = M[np.arange(len(M)), j] * (1 - w) + M[np.arange(len(M)), j + 1] * w
    return pd.Series(val, index=base.index)


def add_strata(p: pd.DataFrame, months: list[int], bins: list[int], px_full: pd.DataFrame | None = None) -> pd.Series:
    """在各事件前一月的橫斷面，依事件前 1–6、7–12 個月累積報酬與市值的分位分格（配對用）。

    優先使用含 2009 年 burn-in 的完整月報酬檔 px_full 計算事件前 1–6 與 7–12 月報酬，
    避免 2011-08 股災對應之 2010-07 安慰劑事件因面板起點在 2010-01 而遺失配對格。
    """
    p = p.sort_values(["firm", "t"])
    if px_full is not None and {"firm", "month", "ret"}.issubset(px_full.columns):
        src = px_full[["firm", "month", "ret"]].copy()
        src["t"] = month_index(src["month"])
        src = src.sort_values(["firm", "t"]).drop_duplicates(["firm", "t"])
    else:
        src = p[["firm", "t", "ret"]].copy()
    lr = np.log1p(src["ret"].clip(lower=-0.99))
    g = lr.groupby(src["firm"])
    src["r6"] = g.transform(lambda s: s.rolling(6, min_periods=6).sum()).where(src.groupby("firm")["t"].diff(5) == 5)
    src["r6_lag"] = src.groupby("firm")["r6"].shift(6).where(src.groupby("firm")["t"].diff(6) == 6)
    m_ret = p[["firm", "t"]].merge(src[["firm", "t", "r6", "r6_lag"]], on=["firm", "t"], how="left")
    r6 = pd.Series(m_ret["r6"].to_numpy(), index=p.index)
    r6_lag = pd.Series(m_ret["r6_lag"].to_numpy(), index=p.index)
    out = pd.Series(np.nan, index=p.index, dtype=object)
    for m in months:
        idx = p.index[p["t"] == m]
        x = pd.DataFrame({"a": r6.loc[idx], "b": r6_lag.loc[idx], "c": p.loc[idx, "log_mcap"]}).dropna()
        if len(x) < 50:
            continue
        q = [pd.qcut(x[c].rank(method="first"), n, labels=False).astype(int).astype(str) for c, n in zip("abc", bins)]
        out.loc[x.index] = q[0] + q[1] + q[2]
    return out


def main() -> None:
    cfg = load_config()
    cc = cfg["crashes"]
    p = pd.read_csv(path("final") / "firm_month_panel.csv", dtype={"firm": str})
    mkt = pd.read_csv(path("intermediate") / "market_monthly.csv")
    det = detect_crashes(mkt, cc)
    det.to_csv(path("tables") / "crash_events_detected.csv", index=False)
    man = path("manual") / "crash_events.csv"
    ev = pd.read_csv(man) if man.exists() else det
    ev = ev[ev["use"] == 1]
    log.info("股災事件（%s）：\n%s", "人工清單" if man.exists() else "自動偵測", ev.to_string(index=False))
    E_list = [int(x) for x in month_index(ev["month"])]
    E_list = [E for E in E_list if p.t.min() <= E + cc["window"][0] and E - 1 <= p.t.max()]

    # 預測跌破曝險：每次事件的市場跌幅（事件前一月到其後 6 個月內低點）。
    # 假事件（真實股災前 13 個月）套用同一次股災的跌幅：「如果股災提早 13 個月發生，會有多少股數跌破」
    mk = mkt.sort_values("month").assign(t=lambda x: month_index(x["month"]))
    if "mkt_close" not in mk:
        mk["mkt_close"] = np.exp(np.log1p(mk["mkt_ret"]).cumsum())
    shift = cc["placebo_shift"]
    P_list = [E + shift for E in E_list]
    p["pred_breach_shout"] = np.nan
    for E in E_list:
        c0 = mk.loc[mk.t == E - 1, "mkt_close"]
        c1 = mk.loc[(mk.t >= E) & (mk.t <= E + 5), "mkt_close"].min()
        drop = float(1 - c1 / c0.iloc[0]) if len(c0) else 0.2
        for EE in [E, E + shift]:
            idx = p.index[p.t == EE - 1]
            p.loc[idx, "pred_breach_shout"] = predicted_breach(p.loc[idx], drop).to_numpy()
        log.info("事件 %s：市場跌幅 %.1f%%，預測跌破股數占比平均 %.3f%%", index_to_month(E), 100 * drop,
                 100 * p.loc[p.t == E - 1, "pred_breach_shout"].mean())

    bins = cc.get("match_bins")
    if bins:
        px_f = path("intermediate") / "prices_monthly.csv"
        px_full = pd.read_csv(px_f, dtype={"firm": str}, usecols=["firm", "month", "ret"]) if px_f.exists() else None
        p["pre_stratum"] = add_strata(p, [E - 1 for E in E_list] + [P - 1 for P in P_list], bins, px_full=px_full)
        log.info("配對格：事件前 1–6 月報酬 %d 分位 × 7–12 月報酬 %d 分位 × 市值 %d 分位；有格的事件前公司 %d 家次",
                 *bins, p["pre_stratum"].notna().sum())

    w = tuple(cc["window"])
    paths, pooled = [], []
    for y in cc["outcomes"]:
        for expo in [cc["exposure"]] + cc["exposure_alt"]:
            if y == expo:
                continue
            c = list(cc["controls"]) + (["pledge_shout"] if cc["control_pledge_level"] and expo != "pledge_shout"
                                        and y != "pledge_shout" else [])
            c = [x for x in c if x != y]
            runs = []
            try:
                for suffix, s in [("", None)] + ([("_matched", "pre_stratum")] if bins else []):
                    r1 = stacked_event_study(p, E_list, y, expo, window=w, ref=cc["ref"], post_controls=c,
                                             cluster="firm", control_mode="full", stratum=s)
                    r2 = stacked_ddd(p, E_list, P_list, y, expo, window=w, ref=cc["ref"], controls=c, cluster="firm",
                                     stratum=s)
                    runs += [("crash_only" + suffix, r1, "post_x_expo"), ("ddd" + suffix, r2, "real_post_x_expo")]
            except Exception as e:          # 樣本不足時跳過，不讓整個流程中斷
                log.warning("略過 y=%s expo=%s：%s", y, expo, e)
            for design, r, term in runs:
                paths.append(r["path"].assign(outcome=y, exposure=expo, design=design))
                pooled.append(r["pooled"].query("term == @term").assign(
                    outcome=y, exposure=expo, design=design, pretrend_F=r["pretrend"]["F"],
                    pretrend_p=r["pretrend"]["p"], n_events=r["n_events"], n_units=r["n_units"]))
    paths = pd.concat(paths, ignore_index=True)
    pooled = pd.concat(pooled, ignore_index=True)
    paths.to_csv(path("tables") / "event_study_path.csv", index=False)
    pooled.to_csv(path("tables") / "event_study_pooled.csv", index=False)
    log.info("合併後期係數（曝險已標準化；ddd＝股災相對平常時期的額外效果）：\n%s",
             pooled[["outcome", "exposure", "design", "coef", "se", "p", "pretrend_p"]].round(4).to_string(index=False))


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    main()
