# 手動下載與資料整理說明

路線 A 的下載程式**未經實測**。本文件列出每個資料的取得方式；
自動下載失敗時照這裡手動處理，檔案放到指定位置後，後續程式不需修改。

資料可以走兩條路，擇一即可：

| 路線 | 指令 | 需要 |
|---|---|---|
| A. 公開資料（預設） | `python main.py --download` | 網路；第 1–4 節 |
| B. TEJ（若取得授權） | `python main.py --tej` | TEJ 匯出檔；見 `docs/tej_alternative.md` |

## 1. 股價、除權息、加權指數（路線 A，自動）

`code/01_download/download_prices.py` 逐日下載，檔案存在就跳過，可隨時中斷再跑。

| 內容 | 網址（config.yaml `sources`） | 存放 |
|---|---|---|
| 上市每日收盤行情（全部） | `https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date=YYYYMMDD&type=ALLBUT0999&response=json` | `data/raw/prices/twse/YYYYMMDD.json` |
| 上櫃每日收盤行情 | 舊版 `.../otc_quotes_no1430/stk_wn1430_result.php?l=zh-tw&d=民國年/MM/DD&se=EW&o=json`；新版 `https://www.tpex.org.tw/www/zh-tw/afterTrading/otc` | `data/raw/prices/tpex/YYYYMMDD.json` |
| 上市除權除息計算結果表 | `https://www.twse.com.tw/rwd/zh/exRight/TWT49U?startDate=YYYY0101&endDate=YYYY1231&response=json` | `data/raw/prices/ex_rights/YYYY.json` |
| 發行量加權股價指數（日，逐月查） | `https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date=YYYYMM01&response=json` | `data/raw/prices/taiex/YYYYMM.json` |

- 上櫃除權息：櫃買中心「除權除息計算結果表」，格式與上市相同時放進同一個 `ex_rights/` 資料夾（檔名加 `_tpex`）。
- 若櫃買中心網址改版，`clean_prices.py` 的 `parse_tpex_day` 欄位位置要跟著改（第一次執行看 log）。

## 2. 董監持股與設質（路線 A，最大的資料風險）

**需要的資料**：每家公司、每個月、每位董監（含法人董監）的「目前持股」與「設質股數」。
公開資訊觀測站 → 股東會及股權 → 董監持股 →「董監事持股餘額明細資料」，依公司代號與年月查詢。

`code/01_download/download_mops_pledge.py` 依這個查詢逐公司逐月下載，存成 `data/raw/pledge/<代號>/<YYYYMM>.html`。
問題是請求量：約 1,800 家 × 204 個月 ≈ 37 萬次，以 3 秒間隔要兩週以上，公開資訊觀測站也會封鎖大量查詢。

**第一步請先確認下列較省力的替代（依序）：**

1. 公開資訊觀測站「彙總報表」中是否有「依月份列出全部公司董監持股及設質」的查詢（例如「董監事持股及設質彙總」類的表）；
   有的話，請求量降為每月一次。用瀏覽器開發者工具（Network）記下查詢端點與參數，填入 `config.yaml` 的 `mops_pledge_endpoint`。
2. 「內部人設質解質公告」（董監事設質、解質的逐筆申報，含日期、股數，可能含質權人）若能依日期區間查全部公司，
   可以改由逐筆事件重建持股與設質（也能得到精確設質日期，改善設質價推估）。
3. 政府資料開放平臺的「上市／上櫃公司董事、監察人持股餘額明細」資料集（證交所、櫃買中心提供）只有最新月份，
   可每月固定下載累積，但無法回溯歷史。
4. 若以上都不可行：先以 `--firms` 只查金管會每月新聞稿列出的「設質比例 ≥50%」公司與同產業對照組，縮小樣本。

**總量核對**：金管會每月新聞稿「上市（櫃）公司 X 年 X 月份董事監察人持股異動及設解質情形」列出全體上市公司
設質股數占董監持股比例（例如 2026 年 4 月為 6.10%，占總發行股數 1.03%）與設質比例 ≥50% 的公司名單。
`clean_pledge.py` 會輸出 `data/intermediate/pledge_aggregate_check.csv`，請挑幾個月與新聞稿比對。

**質權人（選用，RQ3 銀行曝險分攤）**：若設質解質公告有質權人名稱，依「本國銀行／證券商／票券／其他」分類，
整理成 `data/manual/pledgee_shares.csv`（範本 `pledgee_shares_TEMPLATE.csv`）。

## 3. 財務報表（路線 A，大部分自動）

`code/01_download/download_mops_financials.py` 下載公開資訊觀測站「彙總報表」的資產負債表（t163sb05）與綜合損益表（t163sb04），
上市（sii）、上櫃（otc）逐季，自 2013Q1（IFRS）起。

- **2009–2012 年**：IFRS 前的彙總報表格式不同，需另外下載（公開資訊觀測站 → 彙總報表 → 採 IFRSs 前），
  或把分析起點改為 2013 年（`config.yaml` 的 `sample.start_month`；質押分批追蹤的 burn-in 只需要股價，不需要財報）。
- **現金**：彙總表沒有「現金及約當現金」，hazard 模型的 `cash_ta` 會自動拿掉；要保留請改用 XBRL 財報。
- **面額**：`shares_out ＝ 股本 ÷ 10`。2014 年後少數公司採非 10 元面額，請在 `data/manual/` 另建修正檔（待需要時補程式）。

## 4. 財務危機事件（路線 A，需人工）

這是本研究的結果變數，需要人工整理到 `data/manual/distress_events_manual.csv`（範本 `distress_events_TEMPLATE.csv`）。

| event_type | 來源 | 定義 |
|---|---|---|
| `下市_非合併` | 證交所「終止上市公司」（自動下載）、櫃買中心「終止上櫃公司」 | 排除合併、私有化、股份轉換、公開收購 |
| `聲請重整`、`破產` | 公開資訊觀測站重大訊息（關鍵字：重整、破產） | 公告日 |
| `跳票退票` | 重大訊息（關鍵字：跳票、退票、存款不足） | 公告日 |
| `銀行團紓困_債務協商` | 重大訊息（關鍵字：紓困、債權銀行、債務協商、展延） | 公告日 |
| `全額交割`、`停止買賣` | 證交所、櫃買中心「變更交易方法」「停止買賣」公告 | 生效日 |
| `淨值為負` | 財報（權益總計 < 0）或變更交易方法公告的原因 | 財報公告日 |

- `strict` 定義＝下市（非合併）、重整、跳票、紓困、破產；`broad` 再加全額交割、停止買賣、淨值為負（`config.yaml` 可改）。
- 事件很少（上市櫃每年約十幾到幾十件），請涵蓋 2010 年至今。`clean_events.py` 會輸出逐年件數 `distress_events_by_year.csv`。
- **避免資訊洩漏**：這些公告只用來定義結果，不得作為任何解釋變數（本資料包的解釋變數全部來自股價、財報與董監持股）。

## 5. 其他人工檔案

| 檔案 | 必要性 | 內容 |
|---|---|---|
| `data/manual/crash_events.csv` | 已附，已核對 | 股災事件月（2011-08、2015-08、2018-10、2020-03、2022-06、2025-03；2024-08 標 `use=0`），以 TEJ 加權指數月收盤核對，理由寫在 `note` 欄；刪除此檔則改用自動偵測 |
| `data/manual/rf_monthly.csv` | 建議 | 無風險利率（月、年化小數）；範本 `rf_monthly_TEMPLATE.csv`。缺少時以 1% 代替 |
| `data/manual/delisted_firms.csv` | 建議 | 樣本期間內已下市的公司代號，讓董監持股下載包含這些公司（避免存活者偏誤）；`market` 欄填 TWSE／TPEx，只做單一市場時用來篩選 |
| `data/manual/industry_override.csv` | 選用 | 下市公司的產業別（OpenAPI 名單只有現存公司） |
| `data/manual/group_override.csv` | 選用 | TEJ 集團代碼或中華徵信所集團名錄；有的話取代以董監交叉任職推估的集團 |
| `data/manual/pledgee_shares.csv` | 選用 | 質權人類型別設質股數（第 2 節） |

`code/01_download/check_manual.py` 會檢查這些檔案的欄位與類型。
