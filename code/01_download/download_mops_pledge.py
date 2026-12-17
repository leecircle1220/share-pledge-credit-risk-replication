"""下載公開資訊觀測站「董監事持股餘額明細」（每家公司每月：職稱、姓名、目前持股、設質股數）。

狀態：未實測，是本研究最大的資料風險。
- 公開資訊觀測站 2025 年改版（新版 mops.twse.com.tw/mops/#/web/...），舊版介面 mopsov.twse.com.tw 仍可查詢時，
  本程式以 config 的 mops_base／mops_pledge_endpoint 送出查詢；端點名稱與參數需先在瀏覽器開發者工具確認。
- 這個查詢是「逐公司、逐月」：約 1,800 家 × 225 個月 ≈ 40 萬次請求，以 3 秒間隔需要兩週以上，
  而且公開資訊觀測站會封鎖短時間大量查詢的 IP。因此：
  (1) 先確認是否有「彙總」或「依月份查全部公司」的查詢（見 MANUAL_DOWNLOAD.md 第 2 節的候選清單）；
  (2) 若只能逐公司查，先用 --firms 指定金管會每月新聞稿列出的高質押公司與其同產業對照組，縮小範圍；
  (3) 若取得 TEJ「董監持股與質押」資料，改用 main.py --tej，本程式不需執行。

輸出：data/raw/pledge/<公司代號>/<YYYYMM>.html
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _http import fetch  # noqa: E402
from utils import get_logger, load_config, normalize_market, path, sample_markets  # noqa: E402

log = get_logger("mops_pledge")


def firm_list() -> list[str]:
    f = path("raw") / "company"
    want = sample_markets(load_config())
    codes = []
    for name, mk in [("company_twse.json", "TWSE"), ("company_tpex.json", "TPEx")]:
        if mk in want and (f / name).exists():
            d = pd.read_json(f / name, dtype=False)
            col = [c for c in d.columns if "代號" in c or c in ("SecuritiesCompanyCode", "Code")]
            codes += d[col[0]].astype(str).str.strip().tolist() if col else []
    man = path("manual") / "delisted_firms.csv"     # 下市公司（手動補）
    if man.exists():
        dl = pd.read_csv(man, dtype=str)
        if "market" in dl:      # 有市場欄就依 sample.markets 篩；沒有就全部查（寧可多查，避免漏掉下市公司）
            dl = dl[dl["market"].map(normalize_market).isin(want) | dl["market"].isna()]
        codes += dl["firm"].tolist()
    return sorted(set(codes))


def main(firms: list[str] | None, start: str | None, end: str | None) -> None:
    cfg = load_config()
    src = cfg["sources"]
    url = f"{src['mops_base']}/{src['mops_pledge_endpoint']}"
    firms = firms or firm_list()
    months = pd.period_range(start or cfg["sample"]["burn_in_start"], end or cfg["sample"]["end_month"], freq="M")
    log.info("查詢 %d 家 × %d 個月 = %d 次（約 %.1f 天）", len(firms), len(months), len(firms) * len(months),
             len(firms) * len(months) * src["sleep_seconds"] / 86400)
    out, fail = path("raw") / "pledge", 0
    for i, co in enumerate(firms, 1):
        for m in months:
            data = {"encodeURIComponent": 1, "step": 1, "firstin": 1, "off": 1, "queryName": "co_id",
                    "inpuType": "co_id", "TYPEK": "all", "isnewest": 0, "co_id": co,
                    "year": m.year - 1911, "month": f"{m.month:02d}"}
            if fetch(url, out / co / f"{m:%Y%m}.html", data=data, sleep=src["sleep_seconds"]) is None:
                fail += 1
        log.info("%s 完成（%d / %d），累計失敗 %d", co, i, len(firms), fail)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--firms", nargs="*", help="只查這些公司代號")
    ap.add_argument("--start", help="YYYY-MM")
    ap.add_argument("--end", help="YYYY-MM")
    a = ap.parse_args()
    main(a.firms, a.start, a.end)
