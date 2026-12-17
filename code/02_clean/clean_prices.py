"""每日行情 → 公司月資料 data/intermediate/prices_monthly.csv；加權指數＋無風險利率 → market_monthly.csv。

狀態：未實測。證交所 JSON 的欄位位置歷年有變動，程式以欄位名稱關鍵字辨識（「證券代號」「收盤價」「成交股數」
「成交金額」），第一次執行請看 log 的欄位對應。
調整方式：
- share_factor：只累積「除權」（股票股利、分割、減資）造成的股數變動，用來把追繳計算換成一致的股數基準；
- 報酬與波動度：用除權息參考價還原（含現金股利），避免除息日被當成下跌。
輸出欄位見 docs/codebook.md。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import get_logger, load_config, path  # noqa: E402

log = get_logger("clean_prices")


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.replace(",", "").str.replace("--", "").str.strip(), errors="coerce")


def parse_twse_day(f: Path) -> pd.DataFrame:
    js = json.loads(f.read_text(encoding="utf-8"))
    if js.get("stat") != "OK":
        return pd.DataFrame()
    tables = js.get("tables") or [{"fields": js.get(k.replace("data", "fields")), "data": js[k]}
                                  for k in js if k.startswith("data")]
    for t in tables:
        flds = t.get("fields") or []
        if any("證券代號" in x for x in flds) and any("收盤價" in x for x in flds):
            d = pd.DataFrame(t["data"], columns=flds)
            pick = {"firm": [x for x in flds if "證券代號" in x][0], "close": [x for x in flds if "收盤價" in x][0],
                    "volume": [x for x in flds if "成交股數" in x][0], "value": [x for x in flds if "成交金額" in x][0]}
            d = d[list(pick.values())].set_axis(list(pick), axis=1)
            d["firm"] = d["firm"].astype(str).str.strip()
            for c in ["close", "volume", "value"]:
                d[c] = _num(d[c])
            d["date"] = pd.Timestamp(f.stem)
            return d[d["firm"].str.fullmatch(r"\d{4}")]
    return pd.DataFrame()


def parse_tpex_day(f: Path) -> pd.DataFrame:
    js = json.loads(f.read_text(encoding="utf-8"))
    rows = js.get("aaData") or (js.get("tables", [{}])[0].get("data") if js.get("tables") else None)
    if not rows:
        return pd.DataFrame()
    d = pd.DataFrame(rows)
    # 舊版 aaData 欄位順序：代號、名稱、收盤、漲跌、開盤、最高、最低、成交股數、成交金額…（待實測確認）
    d = d.iloc[:, [0, 2, 7, 8]].set_axis(["firm", "close", "volume", "value"], axis=1)
    d["firm"] = d["firm"].astype(str).str.strip()
    for c in ["close", "volume", "value"]:
        d[c] = _num(d[c])
    d["date"] = pd.Timestamp(f.stem)
    return d[d["firm"].str.fullmatch(r"\d{4}")]


def ex_rights(raw: Path) -> pd.DataFrame:
    """證交所 TWT49U：除權息前收盤價、除權息參考價、權／息。回傳 firm, date, ret_adj, share_adj。"""
    rows = []
    for f in sorted((raw / "ex_rights").glob("*.json")):
        js = json.loads(f.read_text(encoding="utf-8"))
        if js.get("stat") != "OK":
            continue
        d = pd.DataFrame(js["data"], columns=js["fields"])
        date_c = [c for c in d.columns if "日期" in c][0]
        code_c = [c for c in d.columns if "代號" in c][0]
        pre_c = [c for c in d.columns if "前收盤" in c][0]
        ref_c = [c for c in d.columns if "參考價" in c][0]
        kind_c = [c for c in d.columns if "權/息" in c or "權／息" in c][0]
        out = pd.DataFrame({"firm": d[code_c].astype(str).str.strip(), "pre": _num(d[pre_c]), "ref": _num(d[ref_c]),
                            "kind": d[kind_c].astype(str)})
        y, m, dd = d[date_c].str.extract(r"(\d+)\D+(\d+)\D+(\d+)").astype(int).T.to_numpy()
        out["date"] = pd.to_datetime(dict(year=np.where(y < 1911, y + 1911, y), month=m, day=dd))
        rows.append(out)
    if not rows:
        log.warning("沒有除權息資料：報酬未還原現金股利，share_factor 全為 1")
        return pd.DataFrame(columns=["firm", "date", "ret_adj", "share_adj"])
    e = pd.concat(rows).dropna(subset=["pre", "ref"])
    e["ret_adj"] = e["pre"] / e["ref"]                                  # 當日報酬需乘上的還原倍數
    e["share_adj"] = np.where(e["kind"].str.contains("權"), e["pre"] / e["ref"], 1.0)   # 含股票股利（權息併計時為近似）
    return e[["firm", "date", "ret_adj", "share_adj"]]


def main() -> None:
    cfg = load_config()
    raw = path("raw") / "prices"
    days = [parse_twse_day(f).assign(market="TWSE") for f in sorted((raw / "twse").glob("*.json"))] + \
           [parse_tpex_day(f).assign(market="TPEx") for f in sorted((raw / "tpex").glob("*.json"))]
    d = pd.concat([x for x in days if not x.empty], ignore_index=True)
    d = d.dropna(subset=["close"]).sort_values(["firm", "date"])
    log.info("每日資料：%d 列、%d 檔", len(d), d.firm.nunique())
    e = ex_rights(raw)
    d = d.merge(e, on=["firm", "date"], how="left")
    d[["ret_adj", "share_adj"]] = d[["ret_adj", "share_adj"]].fillna(1.0)
    d["r"] = d.groupby("firm")["close"].pct_change().add(1).mul(d["ret_adj"]).sub(1)
    d["lr"] = np.log1p(d["r"])
    d["share_factor"] = d.groupby("firm")["share_adj"].cumprod()
    w = cfg["merton"]["vol_window_days"]
    d["sigma_e"] = d.groupby("firm")["lr"].transform(lambda s: s.rolling(w, min_periods=int(0.8 * w)).std()) * np.sqrt(250)
    d["illiq_d"] = d["r"].abs() / d["value"].replace(0, np.nan) * 1e9
    d["month"] = d["date"].dt.strftime("%Y-%m")
    d["px_sf"] = d["close"] * d["share_factor"]                     # 換成一致股數基準的價格，避免月中除權失真
    g = d.groupby(["firm", "month"])
    m = pd.DataFrame({"close": g["close"].last(), "px_sf_mean": g["px_sf"].mean(), "px_sf_min": g["px_sf"].min(),
                      "share_factor": g["share_factor"].last(), "ret": np.expm1(g["lr"].sum()),
                      "sigma_e": g["sigma_e"].last(), "volume": g["volume"].sum(), "value": g["value"].sum(),
                      "illiq": g["illiq_d"].mean(), "market": g["market"].last()}).reset_index()
    m["avg_close"] = m["px_sf_mean"] / m["share_factor"]
    m["min_close"] = m["px_sf_min"] / m["share_factor"]
    m = m.drop(columns=["px_sf_mean", "px_sf_min"])
    m.to_csv(path("intermediate") / "prices_monthly.csv", index=False)
    log.info("寫出 prices_monthly.csv：%d 公司月", len(m))

    # 市場：加權指數月資料＋無風險利率
    rows = []
    for f in sorted((raw / "taiex").glob("*.json")):
        js = json.loads(f.read_text(encoding="utf-8"))
        if js.get("stat") == "OK" and js.get("data"):
            rows.append((f.stem[:4] + "-" + f.stem[4:6], _num(pd.Series([js["data"][-1][-1]])).iloc[0]))
    mk = pd.DataFrame(rows, columns=["month", "mkt_close"]).sort_values("month")
    mk["mkt_ret"] = mk["mkt_close"].pct_change()
    rf_f = Path(cfg["sources"]["rf_file"])
    rf_f = rf_f if rf_f.is_absolute() else path("manual").parent.parent / rf_f
    if rf_f.exists():
        mk = mk.merge(pd.read_csv(rf_f), on="month", how="left")
    else:
        log.warning("沒有 %s，無風險利率暫設 1%%", rf_f)
        mk["rf"] = 0.01
    mk.to_csv(path("intermediate") / "market_monthly.csv", index=False)
    log.info("寫出 market_monthly.csv：%d 個月", len(mk))


if __name__ == "__main__":
    main()
