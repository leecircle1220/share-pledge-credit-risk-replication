"""下載公開資訊觀測站「彙總報表」：資產負債表（t163sb05）與綜合損益表（t163sb04），逐市場、逐季。

狀態：未實測。IFRS 彙總表自 2013Q1（民國 102 年）起；2009–2012 年舊制財報需另以「採 IFRSs 前」的彙總報表
或 XBRL 下載（見 MANUAL_DOWNLOAD.md 第 3 節），或把分析起點改為 2013 年（DD 需要財報負債）。
請求量：2 市場 × 2 報表 × 約 54 季 ≈ 220 次，約 15 分鐘。

輸出：data/raw/financials/{bs,is}_{sii,otc}_{YYYY}Q{q}.html
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _http import fetch  # noqa: E402
from utils import get_logger, load_config, path, sample_markets  # noqa: E402

log = get_logger("mops_fin")


def main() -> None:
    cfg = load_config()
    src = cfg["sources"]
    quarters = pd.period_range(max("2013Q1", str(pd.Period(cfg["sample"]["burn_in_start"], "Q"))),
                               str(pd.Period(cfg["sample"]["end_month"], "Q")), freq="Q")
    out, fail = path("raw") / "financials", 0
    for q in quarters:
        for kind, ep in [("bs", src["mops_bs_endpoint"]), ("is", src["mops_is_endpoint"])]:
            for typek in [t for t, mk in [("sii", "TWSE"), ("otc", "TPEx")] if mk in sample_markets(cfg)]:
                data = {"encodeURIComponent": 1, "step": 1, "firstin": 1, "off": 1, "isQuery": "Y",
                        "TYPEK": typek, "year": q.year - 1911, "season": f"{q.quarter:02d}"}
                f = fetch(f"{src['mops_base']}/{ep}", out / f"{kind}_{typek}_{q.year}Q{q.quarter}.html", data=data,
                          sleep=src["sleep_seconds"], min_bytes=2000)
                fail += f is None
        log.info("%s 完成（累計失敗 %d）", q, fail)


if __name__ == "__main__":
    main()
