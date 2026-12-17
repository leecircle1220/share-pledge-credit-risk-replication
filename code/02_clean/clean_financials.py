"""公開資訊觀測站彙總報表 HTML → data/intermediate/financials_quarterly.csv 與 firm_info.csv。

狀態：未實測。彙總表依產業別分成數張表（一般業、銀行、證券、保險、金控、其他），欄位名稱略有不同，
以關鍵字辨識。單位：新臺幣千元。
- 損益表為年初至今累計數 → 轉為單季，再加總近四季得到 net_income_ttm；
- shares_out ＝ 股本 × 1000 ／ 每股面額 10 元（2014 年起少數公司採非 10 元面額，需以 manual 修正）；
- 彙總表沒有「現金及約當現金」：cash 留空，hazard 的 cash_ta 會缺值。可改用 XBRL，或把 config 的
  hazard.baseline 拿掉 cash_ta。
"""
from __future__ import annotations

import re
import sys
from io import StringIO
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import get_logger, path  # noqa: E402

log = get_logger("clean_fin")
BS = {"current_liab": ["流動負債"], "noncurrent_liab": ["非流動負債"], "total_liab": ["負債總計", "負債總額"],
      "total_assets": ["資產總計", "資產總額"], "equity": ["權益總計", "權益總額"], "capital": ["股本"]}
IS = {"net_income": ["本期淨利（淨損）", "本期淨利(淨損)", "本期稅後淨利（淨損）", "本期淨利"]}


def parse(f: Path, keys: dict) -> pd.DataFrame:
    try:
        tables = pd.read_html(StringIO(f.read_text(encoding="utf-8", errors="ignore")))
    except ValueError:
        return pd.DataFrame()
    out = []
    for t in tables:
        cols = [str(c) for c in t.columns]
        t.columns = cols
        code = [c for c in cols if "代號" in c]
        if not code:
            continue
        d = pd.DataFrame({"firm": t[code[0]].astype(str).str.strip()})
        name = [c for c in cols if "名稱" in c]
        d["name"] = t[name[0]].astype(str) if name else ""
        for k, ws in keys.items():
            hit = [c for c in cols if any(c == w or c.startswith(w) for w in ws)]
            if k == "current_liab":
                hit = [c for c in hit if not c.startswith("非")]
            d[k] = pd.to_numeric(t[hit[0]].astype(str).str.replace(",", ""), errors="coerce") if hit else np.nan
        out.append(d)
    return pd.concat(out) if out else pd.DataFrame()


def main() -> None:
    raw = path("raw") / "financials"
    bs, inc = [], []
    for f in sorted(raw.glob("*.html")):
        m = re.match(r"(bs|is)_(sii|otc)_(\d{4})Q(\d)", f.stem)
        if not m:
            continue
        kind, typek, y, q = m.groups()
        d = parse(f, BS if kind == "bs" else IS)
        if d.empty:
            continue
        d["quarter"], d["market"] = f"{y}Q{q}", "TWSE" if typek == "sii" else "TPEx"
        (bs if kind == "bs" else inc).append(d)
    b = pd.concat(bs).drop_duplicates(["firm", "quarter"])
    i = pd.concat(inc).drop_duplicates(["firm", "quarter"])
    i["year"], i["q"] = i["quarter"].str[:4], i["quarter"].str[-1].astype(int)
    i = i.sort_values(["firm", "year", "q"])
    i["ni_q"] = i["net_income"] - i.groupby(["firm", "year"])["net_income"].shift(1).fillna(0)
    i["net_income_ttm"] = i.groupby("firm")["ni_q"].transform(lambda s: s.rolling(4, min_periods=4).sum())
    fin = b.merge(i[["firm", "quarter", "net_income_ttm"]], on=["firm", "quarter"], how="left")
    fin["shares_out"] = fin["capital"] * 1000 / 10
    fin["cash"] = np.nan
    cols = ["firm", "quarter", "current_liab", "noncurrent_liab", "total_liab", "total_assets", "equity",
            "net_income_ttm", "cash", "shares_out"]
    fin[cols].to_csv(path("intermediate") / "financials_quarterly.csv", index=False)
    log.info("寫出 financials_quarterly.csv：%d 公司季", len(fin))

    # 公司基本資料（名稱、市場、產業）：以 OpenAPI 名單為主，彙總表補下市公司名稱
    info = b.sort_values("quarter").groupby("firm").agg(name=("name", "last"), market=("market", "last")).reset_index()
    comp = path("raw") / "company"
    ind = []
    for nm in ["company_twse.json", "company_tpex.json"]:
        if (comp / nm).exists():
            c = pd.read_json(comp / nm, dtype=False)
            code = [x for x in c.columns if "代號" in x or x in ("SecuritiesCompanyCode",)]
            indc = [x for x in c.columns if "產業" in x or x in ("SecuritiesIndustryCode",)]
            if code and indc:
                ind.append(c[[code[0], indc[0]]].set_axis(["firm", "industry"], axis=1))
    if ind:
        info = info.merge(pd.concat(ind).drop_duplicates("firm"), on="firm", how="left")
    man = path("manual") / "industry_override.csv"           # 下市公司的產業別（手動）
    if man.exists():
        o = pd.read_csv(man, dtype=str)
        info = info.merge(o, on="firm", how="left", suffixes=("", "_m"))
        info["industry"] = info["industry_m"].fillna(info.get("industry"))
        info = info.drop(columns=["industry_m"])
    info.to_csv(path("intermediate") / "firm_info.csv", index=False)
    log.info("寫出 firm_info.csv：%d 家；產業缺值 %d 家", len(info), info["industry"].isna().sum() if "industry" in info else len(info))


if __name__ == "__main__":
    main()
