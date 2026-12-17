"""下載每日全部股票收盤行情（上市、上櫃）、上市除權息結果、加權指數。逐日快取、可中斷續傳。

狀態：未實測。
請求量：2009–2025 約 4,150 個交易日 × 2 市場，加上除權息與指數，間隔 3 秒約需 7 小時，可分次執行。
非交易日證交所會回傳 stat != OK 的小檔，同樣快取，避免重抓。

輸出：data/raw/prices/twse/YYYYMMDD.json、data/raw/prices/tpex/YYYYMMDD.json、
      data/raw/prices/ex_rights/YYYY.json、data/raw/prices/taiex/YYYYMM.json
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _http import fetch  # noqa: E402
from utils import get_logger, load_config, path, sample_markets  # noqa: E402

log = get_logger("prices")


def main(start: str | None, end: str | None) -> None:
    cfg = load_config()
    src, sl = cfg["sources"], cfg["sources"]["sleep_seconds"]
    start = start or cfg["sample"]["burn_in_start"] + "-01"
    end = end or (pd.Period(cfg["sample"]["end_month"], "M").end_time.strftime("%Y-%m-%d"))
    days = pd.bdate_range(start, end)
    raw = path("raw") / "prices"
    want = sample_markets(cfg)          # 只做上市就不下載上櫃行情，反之亦然；加權指數一律下載
    log.info("樣本市場：%s", sorted(want))
    miss = 0
    for i, d in enumerate(days, 1):
        ymd = d.strftime("%Y%m%d")
        if "TWSE" in want and fetch(src["twse_daily_all"], raw / "twse" / f"{ymd}.json",
                                    params={"date": ymd, "type": "ALLBUT0999", "response": "json"}, sleep=sl) is None:
            miss += 1
        roc = f"{d.year - 1911}/{d:%m/%d}"
        if "TPEx" in want and fetch(src["tpex_daily_legacy"], raw / "tpex" / f"{ymd}.json",
                                    params={"l": "zh-tw", "d": roc, "se": "EW", "o": "json"}, sleep=sl) is None:
            miss += 1
        if i % 100 == 0:
            log.info("已處理 %d / %d 個營業日（失敗 %d）", i, len(days), miss)
    for y in range(days[0].year, days[-1].year + 1) if "TWSE" in want else []:
        fetch(src["twse_ex_rights"], raw / "ex_rights" / f"{y}.json",
              params={"startDate": f"{y}0101", "endDate": f"{y}1231", "response": "json"}, sleep=sl)
    for m in pd.period_range(days[0], days[-1], freq="M"):
        fetch(src["twse_index_hist"], raw / "taiex" / f"{m:%Y%m}.json",
              params={"date": f"{m:%Y%m}01", "response": "json"}, sleep=sl)
    log.info("完成；失敗 %d 個檔案（重跑會只補抓缺的）", miss)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", help="YYYY-MM-DD，預設 config 的 burn_in_start")
    ap.add_argument("--end", help="YYYY-MM-DD，預設 config 的 end_month 月底")
    a = ap.parse_args()
    main(a.start, a.end)
