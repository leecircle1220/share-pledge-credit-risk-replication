"""合併成公司 × 月分析面板 data/final/firm_month_panel.csv。

內容：違約距離、質押與斷頭價距離指標、控制變數、未來 h 個月的 DD 與 ΔDD、未來 12 個月財務危機。
防止資訊洩漏：
- 所有解釋變數只用 t 月底以前可得的資料（財報依公告落後對齊，見 merton_dd.py）；
- 財務危機結果只看 (t, t+12] 月，事件當月與之後的公司月從存活樣本移除（absorbing state）；
- 用來「定義」違約的公告（全額交割、跳票、重整等）不進入任何解釋變數。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import get_logger, keep_markets, load_config, month_index, path  # noqa: E402

log = get_logger("firm_month")


def lead(df: pd.DataFrame, col: str, h: int, unit="firm", t="t") -> pd.Series:
    """同一單位 t+h 月的值（h<0 為落後），以月索引對齊，月份有缺口也不會錯位。"""
    s = df[[unit, t, col]].copy()
    s[t] = s[t] - h
    m = df[[unit, t]].merge(s, on=[unit, t], how="left")
    return pd.Series(m[col].to_numpy(), index=df.index)


def rolling_beta(df: pd.DataFrame, win=36, minp=12) -> pd.Series:
    # minp=12：資料自 2009-01 起，分析起點 2010-01 就要有 beta（2011-08 股災的安慰劑事件 2010-07 也需要）
    def one(g):
        cov = g["ret"].rolling(win, min_periods=minp).cov(g["mkt_ret"])
        var = g["mkt_ret"].rolling(win, min_periods=minp).var()
        return cov / var
    return df.groupby("firm", group_keys=False)[["ret", "mkt_ret"]].apply(one)


def distress_flags(panel: pd.DataFrame, events: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    dc = cfg["distress"]
    H = dc["horizon_months"]
    # 右設限：結果視窗超出資料最後一個月的公司月設為缺值，不把「還沒觀察到」的事件當成沒有發生
    censored = panel["t"] + H > panel["t"].max()
    ev = events.copy()
    ev["t_ev"] = month_index(pd.to_datetime(ev["event_date"]).dt.strftime("%Y-%m"))
    for label, types in [("strict", dc["strict_types"]), ("broad", dc["broad_types"])]:
        first = ev[ev["event_type"].isin(types)].groupby("firm")["t_ev"].min()
        te = panel["firm"].map(first)
        panel[f"alive_{label}"] = (te.isna() | (panel["t"] < te)).astype(int)
        panel[f"distress_{label}_f{H}"] = ((te > panel["t"]) & (te <= panel["t"] + H)).astype(float).mask(censored)
    # 市場法：Merton PD 首次超過門檻
    hit = panel.loc[panel["pd_merton"] > dc["market_based_pd"]].groupby("firm")["t"].min()
    te = panel["firm"].map(hit)
    panel["alive_pd"] = (te.isna() | (panel["t"] < te)).astype(int)
    panel[f"distress_pd_f{H}"] = ((te > panel["t"]) & (te <= panel["t"] + H)).astype(float).mask(censored)
    return panel


def build(cfg: dict) -> pd.DataFrame:
    dd = pd.read_csv(path("final") / "dd_monthly.csv", dtype={"firm": str})
    mcall = pd.read_csv(path("final") / "margin_call_monthly.csv", dtype={"firm": str})
    prices = pd.read_csv(path("intermediate") / "prices_monthly.csv", dtype={"firm": str})
    info = pd.read_csv(path("intermediate") / "firm_info.csv", dtype={"firm": str})
    mkt = pd.read_csv(path("intermediate") / "market_monthly.csv")
    ef = path("intermediate") / "distress_events.csv"          # 由 02_clean/clean_events.py 產生
    events = pd.read_csv(ef, dtype={"firm": str}) if ef.exists() else \
        pd.DataFrame(columns=["firm", "event_date", "event_type"])
    if events.empty:
        log.warning("沒有財務危機事件檔 %s，hazard 只能用市場法（Merton PD）定義", ef)
    links_f = path("final") / "firm_links.csv"
    links = pd.read_csv(links_f, dtype={"firm": str}) if links_f.exists() else None

    pcols = ["firm", "month", "ret", "volume", "value", "illiq"] + (["market"] if "market" in prices else [])
    p = dd.merge(prices[pcols].rename(columns={"market": "market_m"}), on=["firm", "month"], how="left")
    p = p.merge(mcall, on=["firm", "month"], how="left")
    p = p.merge(info[["firm", "market", "industry"]], on="firm", how="left")
    p = p.merge(mkt[["month", "mkt_ret", "rf"]], on="month", how="left")
    p = p[~p["industry"].isin(cfg["sample"]["exclude_industries"])]
    p = keep_markets(p, cfg, log)     # sample.markets：只做上市／只做上櫃／兩者（逐月市場別優先，可處理上櫃轉上市）
    p = p.drop(columns=["market_m"], errors="ignore")
    p["t"] = month_index(p["month"])
    p = p.sort_values(["firm", "t"]).reset_index(drop=True)

    # 質押指標（無質押紀錄＝0）
    fill0 = ["shares_pledged", "shares_held", "loan", "coll", "breach", "near", "new_breach", "pledge_ratio"] + \
        [c for c in p.columns if c.startswith(("breach_if_", "loan_if_"))]
    fill0 += [c for c in p.columns if c.startswith(("loan_ok", "sh_ok", "e_", "es_", "ep_", "pmax_", "r_", "ry_"))
              or c in ("pend1", "obs1", "pend1_c", "obs1_c")]
    p[fill0] = p[fill0].fillna(0)
    so = p["shares_out"]
    if "es_touch3" in p:
        # 追繳機率模型（call_prob.py）：預期 3 個月內跌破追繳線的設質股數（含已跌破）占流通股數；
        # 公司層級機率＝最近一批的機率，已跌破的公司為 1
        p["ecall3_shout"] = (p["breach"] + p["es_touch3"]) / so
        p["ecall1_shout"] = (p["breach"] + p["es_close1"]) / so
        p["pfirm3"] = np.where(p["breach"] > 0, 1.0, p["pmax_touch3"])
    p["pledge_shout"] = p["shares_pledged"] / so
    p["near_call_shout"] = p["near"] / so
    p["breach_shout"] = p["breach"] / so
    p["insider_shout"] = p["shares_held"] / so
    for c in [c for c in p.columns if c.startswith("breach_if_")]:
        p[c.replace("breach_if_", "pbr_")] = p[c] / so          # 若再跌 x% 會跌破的股數／流通股數
    p["breach_to_volume"] = np.where(p["volume"] > 0, p["breach"] / p["volume"], 0.0)
    # 過去 6 個月（含本月）最大跌破比例：追繳通常在幾週內處理完，月底快照會漏掉，「曾被追繳」較穩定
    lags = pd.concat([lead(p, "breach_shout", -k) for k in range(1, 6)], axis=1)
    p["breach_max6"] = pd.concat([p["breach_shout"], lags], axis=1).max(axis=1)
    bins = cfg["analysis"]["dmc_bins"]
    labels = ["breached", "d00_10", "d10_25", "d25p"]
    p["dmc_bin"] = pd.cut(p["dmc_wavg"], bins=[float(b) for b in bins], labels=labels, right=False).astype(object)
    p.loc[p["shares_pledged"] <= 0, "dmc_bin"] = "none"
    p["dmc_bin"] = p["dmc_bin"].fillna("none")

    # 控制變數
    p["log_mcap"] = np.log(p["E"])
    p["leverage"] = p["F"] / (p["E"] + p["F"])
    p["roa"] = p["net_income_ttm"] / p["total_assets"]
    p["cash_ta"] = p["cash"] / p["total_assets"]
    mkt12 = mkt.sort_values("month").assign(
        mkt_12m=lambda x: np.exp(np.log1p(x["mkt_ret"]).rolling(12, min_periods=10).sum()) - 1)
    p = p.merge(mkt12[["month", "mkt_12m"]], on="month", how="left")
    p["ret_12m_ex"] = p["ret_12m"] - p["mkt_12m"]
    p["beta"] = rolling_beta(p).reindex(p.index)
    p["d_insider_shout"] = p["insider_shout"] - lead(p, "insider_shout", -1)
    p["d_pledge_shout"] = p["pledge_shout"] - lead(p, "pledge_shout", -1)

    # 結果變數
    for h in cfg["analysis"]["horizons"]:
        p[f"dd_f{h}"] = lead(p, "dd", h)
        p[f"d_dd_f{h}"] = p[f"dd_f{h}"] - p["dd"]
    p["d_dd"] = p["dd"] - lead(p, "dd", -1)
    p = distress_flags(p, events, cfg)

    # 集團與產業同儕
    p["year"] = p["month"].str[:4].astype(int)
    if links is not None:
        p = p.merge(links[["firm", "year", "group_id", "group_size"]], on=["firm", "year"], how="left")
    p = p[p["month"] >= cfg["sample"]["start_month"]].reset_index(drop=True)
    return p


def main() -> None:
    cfg = load_config()
    p = build(cfg)
    f = path("final") / "firm_month_panel.csv"
    p.to_csv(f, index=False)
    H = cfg["distress"]["horizon_months"]
    log.info("寫出 %s：%d 公司月、%d 家公司、%s 到 %s", f, len(p), p.firm.nunique(), p.month.min(), p.month.max())
    log.info("有質押公司月 %.1f%%；接近斷頭（20%% 內）%.1f%%；已跌破 %.1f%%",
             100 * (p.pledge_shout > 0).mean(), 100 * (p.near_call_shout > 0).mean(), 100 * (p.breach_shout > 0).mean())
    cens = p[f"distress_pd_f{H}"].isna()
    if cens.any():
        log.info("違約結果視窗不完整（右設限）：%s 到 %s 的 %d 公司月不進 hazard 模型", p.loc[cens, "month"].min(),
                 p.loc[cens, "month"].max(), int(cens.sum()))
    for lab in ["strict", "broad", "pd"]:
        a = p[(p[f"alive_{lab}"] == 1) & p[f"distress_{lab}_f{H}"].notna()]
        log.info("財務危機（%s）：未來 %d 個月內發生的公司月 %d（%.2f%%），事件公司 %d 家", lab, H,
                 a[f"distress_{lab}_f{H}"].sum(), 100 * a[f"distress_{lab}_f{H}"].mean(),
                 a.loc[a[f"distress_{lab}_f{H}"] == 1, "firm"].nunique())


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    main()
