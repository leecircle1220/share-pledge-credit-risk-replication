"""下載上市、上櫃公司基本資料與終止上市（櫃）名單。

狀態：未實測。第一次執行請看 log 的欄位名稱是否與 clean 程式預期相同。
注意存活者偏誤：OpenAPI 只列「目前」上市櫃的公司，樣本期間內下市的公司必須由終止上市（櫃）名單補回，
否則財務危機事件會系統性遺漏（下市公司正是我們要找的違約公司）。

輸出：data/raw/company/company_twse.json、company_tpex.json、delisted_twse.json
      終止上櫃名單需手動，見 data/raw/MANUAL_DOWNLOAD.md 第 4 節
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _http import fetch  # noqa: E402
from utils import get_logger, load_config, path  # noqa: E402

log = get_logger("company_list")


def main() -> None:
    cfg = load_config()
    src, sl = cfg["sources"], cfg["sources"]["sleep_seconds"]
    out = path("raw") / "company"
    for name, url, params in [("company_twse.json", src["twse_company"], None),
                              ("company_tpex.json", src["tpex_company"], None),
                              ("delisted_twse.json", src["twse_delisted"], {"response": "json"})]:
        f = fetch(url, out / name, params=params, sleep=sl)
        if f is None:
            log.error("下載失敗：%s（請依 MANUAL_DOWNLOAD.md 手動下載）", url)
            continue
        try:
            js = json.loads(f.read_text(encoding="utf-8"))
            rows = js if isinstance(js, list) else js.get("data", [])
            keys = list(rows[0].keys()) if rows and isinstance(rows[0], dict) else js.get("fields", [])
            log.info("%s：%d 筆，欄位 %s", name, len(rows), keys[:10])
        except Exception as e:  # 格式改版時只記錄，不中斷
            log.warning("%s 不是預期的 JSON：%s", name, e)


if __name__ == "__main__":
    main()
