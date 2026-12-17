"""合併財務危機事件 → data/intermediate/distress_events.csv（firm, event_date, event_type, source）。

來源：
1. data/manual/distress_events_manual.csv：人工整理的重訊事件（跳票退票、聲請重整、銀行團紓困、全額交割、
   停止買賣、淨值為負、終止上櫃等），欄位見 distress_events_TEMPLATE.csv；
2. data/intermediate/distress_events_tej.csv：路線 B 由 import_tej.py 從 TEJ 公司基本資料產生；
3. data/raw/distress/delisted_twse.json：證交所終止上市名單；原因含「合併」「私有化」「股份轉換」「公開收購」
   的不算財務危機（event_type＝下市_非財務，不進入 strict／broad 定義）。
event_type 必須是 config 的 strict_types／broad_types 之一或「下市_非財務」，否則 check_manual.py 會報錯。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import get_logger, path  # noqa: E402

log = get_logger("clean_events")
NON_DISTRESS = ["合併", "私有化", "股份轉換", "公開收購", "轉上市", "分割", "控股"]


def roc_date(s: str) -> str | None:
    m = re.search(r"(\d{2,4})\D+(\d{1,2})\D+(\d{1,2})", str(s))
    if not m:
        return None
    y, mo, d = map(int, m.groups())
    return f"{y + 1911 if y < 1911 else y:04d}-{mo:02d}-{d:02d}"


def main() -> None:
    ev = []
    man = path("manual") / "distress_events_manual.csv"
    if man.exists():
        m = pd.read_csv(man, dtype={"firm": str})
        ev.append(m[["firm", "event_date", "event_type", "source"]])
        log.info("人工事件 %d 筆", len(m))
    tej = path("intermediate") / "distress_events_tej.csv"
    if tej.exists():
        t = pd.read_csv(tej, dtype={"firm": str})
        ev.append(t[["firm", "event_date", "event_type", "source"]])
        log.info("TEJ 事件 %d 筆", len(t))
    f = path("raw") / "distress" / "delisted_twse.json"
    if f.exists():
        js = json.loads(f.read_text(encoding="utf-8"))
        d = pd.DataFrame(js.get("data", []), columns=js.get("fields"))
        if not d.empty:
            code = [c for c in d.columns if "代號" in c][0]
            date = [c for c in d.columns if "日期" in c][0]
            why = [c for c in d.columns if "原因" in c or "事由" in c]
            reason = d[why[0]].astype(str) if why else pd.Series("", index=d.index)
            t = pd.DataFrame({"firm": d[code].astype(str).str.strip(), "event_date": d[date].map(roc_date),
                              "event_type": ["下市_非財務" if any(k in r for k in NON_DISTRESS) else "下市_非合併"
                                             for r in reason], "source": "證交所終止上市名單：" + reason})
            ev.append(t)
            log.info("證交所終止上市 %d 筆，其中非財務因素 %d 筆", len(t), (t.event_type == "下市_非財務").sum())
    if not ev:
        log.warning("沒有任何事件來源；hazard 只能用市場法定義")
        out = pd.DataFrame(columns=["firm", "event_date", "event_type", "source"])
    else:
        out = pd.concat(ev, ignore_index=True).dropna(subset=["event_date"])
        out = out.sort_values(["firm", "event_date"]).drop_duplicates(["firm", "event_date", "event_type"])
    out.to_csv(path("intermediate") / "distress_events.csv", index=False)
    log.info("事件總數 %d；各類型：\n%s", len(out), out.event_type.value_counts().to_string())
    yr = out.assign(y=out.event_date.str[:4]).groupby(["y", "event_type"]).size().unstack(fill_value=0)
    yr.to_csv(path("intermediate") / "distress_events_by_year.csv")


if __name__ == "__main__":
    main()
