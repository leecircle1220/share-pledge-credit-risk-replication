"""下載可自動取得的財務危機相關名單；其餘（跳票、重整、紓困等重訊）需手動整理。

狀態：未實測。
- 終止上市公司：證交所 suspendListing（含終止日期與原因，可區分合併、私有化與財務因素）。
- 全額交割（變更交易方法）、停止買賣：證交所與櫃買中心公告，目前沒有確認可用的歷史查詢 API，
  先列為手動（MANUAL_DOWNLOAD.md 第 4 節），程式只下載證交所「終止上市」名單。
- 防止資訊洩漏：這些名單只用來定義「結果」，任何公告文字都不進入解釋變數。

輸出：data/raw/distress/delisted_twse.json
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _http import fetch  # noqa: E402
from utils import get_logger, load_config, path  # noqa: E402

log = get_logger("distress_lists")


def main() -> None:
    cfg = load_config()
    src = cfg["sources"]
    f = fetch(src["twse_delisted"], path("raw") / "distress" / "delisted_twse.json", params={"response": "json"},
              sleep=src["sleep_seconds"])
    log.info("終止上市名單：%s", f if f else "下載失敗，請手動")
    log.info("全額交割、停止買賣、上櫃終止與重訊事件請依 MANUAL_DOWNLOAD.md 第 4 節整理到 "
             "data/manual/distress_events_manual.csv")


if __name__ == "__main__":
    main()
