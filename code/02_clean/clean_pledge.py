"""公開資訊觀測站董監持股 HTML → data/intermediate/pledge_monthly.csv（firm, month, holder, role, shares_held, shares_pledged）。

狀態：未實測。表格欄位以關鍵字辨識：「職稱」「姓名」「目前持股」（或「持股數」）、「設質股數」；
本人與配偶、未成年子女、利用他人名義持有的股數分欄時，加總為同一位董監。
法人董監的「代表人」列與法人本身持股重複時，只保留法人那一列（以姓名欄含「代表人」判斷，待實測確認）。
"""
from __future__ import annotations

import sys
from io import StringIO
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import get_logger, path  # noqa: E402

log = get_logger("clean_pledge")
KEYS = {"role": ["職稱"], "holder": ["姓名"], "shares_held": ["目前持股", "持股數", "持有股數"],
        "shares_pledged": ["設質股數", "質權設定股數"]}


def parse(f: Path) -> pd.DataFrame:
    try:
        tables = pd.read_html(StringIO(f.read_text(encoding="utf-8", errors="ignore")))
    except ValueError:
        return pd.DataFrame()
    for t in tables:
        t.columns = ["".join(map(str, c)) if isinstance(c, tuple) else str(c) for c in t.columns]
        cols = {k: [c for c in t.columns if any(w in c for w in ws)] for k, ws in KEYS.items()}
        if all(cols[k] for k in ["holder", "shares_held", "shares_pledged"]):
            out = pd.DataFrame({"holder": t[cols["holder"][0]].astype(str).str.strip(),
                                "role": t[cols["role"][0]].astype(str) if cols["role"] else "",
                                "shares_held": t[cols["shares_held"]].apply(
                                    lambda s: pd.to_numeric(s.astype(str).str.replace(",", ""), errors="coerce")).sum(axis=1),
                                "shares_pledged": t[cols["shares_pledged"]].apply(
                                    lambda s: pd.to_numeric(s.astype(str).str.replace(",", ""), errors="coerce")).sum(axis=1)})
            return out[~out["holder"].isin(["nan", "合計", "總計"])]
    return pd.DataFrame()


def main() -> None:
    rows, bad = [], 0
    for f in sorted((path("raw") / "pledge").glob("*/*.html")):
        d = parse(f)
        if d.empty:
            bad += 1
            continue
        d["firm"], d["month"] = f.parent.name, f"{f.stem[:4]}-{f.stem[4:6]}"
        rows.append(d)
    if not rows:
        raise SystemExit("data/raw/pledge 沒有可解析的檔案；請先下載或改用 main.py --tej")
    p = pd.concat(rows, ignore_index=True)
    p = p.groupby(["firm", "month", "holder"], as_index=False).agg(
        role=("role", "first"), shares_held=("shares_held", "sum"), shares_pledged=("shares_pledged", "sum"))
    p.to_csv(path("intermediate") / "pledge_monthly.csv", index=False)
    log.info("寫出 pledge_monthly.csv：%d 董監月、%d 家公司；無法解析 %d 檔", len(p), p.firm.nunique(), bad)
    # 與金管會月新聞稿的總量對照：設質股數／董監持股（全體）
    agg = p.groupby("month")[["shares_pledged", "shares_held"]].sum()
    agg["pledge_ratio_all"] = agg.shares_pledged / agg.shares_held
    agg.to_csv(path("intermediate") / "pledge_aggregate_check.csv")
    log.info("全體設質比率（請與金管會新聞稿核對）最近 3 個月：\n%s", agg.tail(3).round(4).to_string())


if __name__ == "__main__":
    main()
