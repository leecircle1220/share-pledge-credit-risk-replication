# Replication Package：董監股權質押、追繳機率模型與金融市場信用風險預警

> **中文摘要**　本資料包依美國經濟學會（AEA）Data Editor 的 replication package 範本整理，對應研究報告
> 〈董監股權質押、追繳機率模型與金融市場信用風險預警〉。各資料來源、授權、運算需求與「表圖 ↔ 程式 ↔ 輸出檔」對照見下文。
>
> **資料限制（請先讀）**　實證結果使用台灣經濟新報（TEJ）的訂閱資料，授權不允許公開散布，因此**本資料包不含任何 TEJ 原始檔，
> 也不含由它產生的公司或董監層級資料**（`data/raw/tej/`、`data/intermediate/`、`data/final/`、`hazard_oos_predictions.csv`）。
> 隨附的是全部程式、彙總統計表與圖，以及模擬資料自我測試。依有無 TEJ 授權，可以做到的重現程度如下：
>
> | 你有的資料 | 指令 | 可以重現什麼 |
> |---|---|---|
> | 沒有 TEJ 授權 | `python main.py --selftest` | 以模擬資料跑完全部建構與分析程式，17 項檢查應全部通過；並可對照 `output/tables/`、`output/figures/` 的真實資料彙總結果 |
> | 有 TEJ 授權 | 依 `docs/tej_alternative.md` 匯出後執行 `python main.py --tej` | 從原始匯出檔重現全部表圖 |
>
> **報告的結果全部來自路線 B（TEJ）。** 另附的路線 A（公開資料）下載與清理程式未經實測；使用時請看 `output/logs/` 各步驟的 log，並依 `data/raw/MANUAL_DOWNLOAD.md` 處理。

## Overview

本資料包建構台灣上市櫃公司（排除金融業）2010-01 至 2025-12 的「公司 × 月」面板（資料自 2009-01 起，2009 年為 burn-in），衡量董監股權質押的追繳風險，並估計它對企業信用風險的影響。核心步驟如下：

1. **逐批重建質押借款**：從每位董監每月的「設質股數」變動，推得每一批質押的設質時點與參考價；以假設的質押成數（預設 60%）與維持率（130%）算出每批的追繳價，再由月底股價得到「已跌破追繳線」「距追繳線 20% 以內」的股數、斷頭價距離（DMC），以及股價再跌 0–60% 時會跌破的股數與借款格點。
2. **追繳機率模型**（`call_prob.py`）：把每批質押的斷頭價距離與股價波動度換成「未來 1 或 3 個月內觸及追繳線的機率」（幾何布朗運動的首次通過機率），加總成公司層級的預期跌破股數與借款，以及市場層級的「預期追繳借款」指數。
3. **違約距離**：Bharath–Shumway（2008）簡化 Merton DD；財報依公告落後月數對齊，不使用未來資訊。
4. **實證三部分**：第一部分校準追繳機率模型（事前與條件於實際大盤報酬，AUC、Brier、借款實際／預期）；第二部分以預期跌破股數占比預測未來 DD 變動（面板固定效果，並依追繳機率分組）；第三部分建構追繳機率指數，並以同一模型做擔保品壓力測試（賤賣回饋參數 λ 格點、壓力波動度、歷史回測、產業別）。
5. **補充分析**：接近／已跌破門檻（報告附錄表 B10「門檻衡量的對照」）與股災堆疊事件研究、三重差分（附錄表 B11「股災事件研究」）收錄於報告附錄；集團傳染與 hazard 預警模型也會執行並輸出，報告只在研究限制中摘要說明。

一個主程式 `main.py` 執行全部步驟，產生 CSV 表格、六張圖與 `summary.md`。資料可走兩條路：**路線 A** 全部用公開資料（程式已附，未經實測）；**路線 B** 以 TEJ 匯出檔取代下載與清理（`python main.py --tej`），後續程式完全相同。**報告的所有實證結果都走路線 B。**

## Data Availability and Provenance Statements

### Statement about Rights

- [x] I certify that the author(s) of the manuscript have legitimate access to and permission to use the data used in this manuscript.
- [ ] I certify that the author(s) of the manuscript have documented permission to redistribute/publish the data contained within this replication package.

作者透過所屬大學訂閱的 TEJ 校園授權，合法取得並使用本研究的資料，但**沒有**再散布的權利，所以第二項不勾。路線 A 的資料是證交所、櫃買中心、公開資訊觀測站與金管會公開發布的資料，本研究的結果沒有用到，也未隨資料包提供。

### License for Data

TEJ 資料依訂閱契約使用，不在本資料包的授權範圍內。作者整理的人工檔案（`data/manual/` 下的 `crash_events.csv` 與各範本）採 CC BY 4.0。證交所與櫃買中心 OpenAPI、政府資料開放平臺的資料適用「政府資料開放授權條款－第 1 版」（相容於 CC BY 4.0）；證交所、櫃買中心、公開資訊觀測站網站查詢頁面的資料依各網站使用條款。

### Summary of Availability

- [ ] All data **are** publicly available.（只走路線 A 時適用）
- [x] Some data **cannot be made** publicly available.（報告的實證走路線 B：TEJ 訂閱資料）
- [ ] **No data can be made** publicly available.

### Restricted data: TEJ（報告實證使用的資料）

**中文說明**　本研究的董監持股與設質、股價、財報、公司基本資料、加權指數與定存利率，全部取自台灣經濟新報（Taiwan Economic Journal, TEJ）資料庫。TEJ 是付費訂閱的商業資料庫，授權條款不允許訂閱者把資料公開或轉交第三人，因此本資料包只提供程式、彙總結果與取得步驟。

| 項目 | 說明 |
|---|---|
| 資料提供者 | 台灣經濟新報文化事業股份有限公司（TEJ），<https://www.tej.com.tw> |
| 使用的產品 | TEJ NEXT 網頁版（<https://next.tejwin.com/>），「特殊轉檔」功能手動匯出 CSV；與 TEJ PRO 共用帳號 |
| 誰可以取得 | 所屬學校或機構有訂閱 TEJ 的師生與研究人員，以機構信箱註冊帳號；沒有機構訂閱者需直接向 TEJ 洽購 |
| 費用與時間 | 訂閱機構的使用者通常不需另外付費，其餘由 TEJ 報價；匯出約 25 個檔，手動操作約需半天到一天 |
| 匯出時間 | 2026-12-01（TEJ 會回溯修正歷史資料，之後匯出的數字可能略有差異） |
| 期間與範圍 | 2009-01 至 2025-12，上市、上櫃、已下市與已下櫃公司；財報自 2008Q1 起，用來計算近四季淨利 |
| 匯出清單與步驟 | [`docs/tej_alternative.md`](docs/tej_alternative.md)：9 種檔案的資料表、欄位、期間、單位、列數與逐步操作 |
| 放置位置 | `data/raw/tej/`，檔名須與清單一致；欄位對照在 `config.yaml` 的 `tej` 區塊 |
| 執行 | `python main.py --tej` |

以下檔案因授權限制不提供，並由 `.gitignore` 排除。有 TEJ 匯出檔時，程式會全部重新產生：

- `data/raw/tej/*.csv`：TEJ 原始匯出檔。
- `data/intermediate/*.csv`、`data/final/*.csv`：由 TEJ 產生的公司、董監或逐批質押層級資料。
- `output/tables/hazard_oos_predictions.csv`：公司 × 月的模型預測值，含公司代號與財務危機旗標。

`output/tables/`、`output/figures/` 與 `output/robustness_breach_none/` 只保留彙總統計（市場、產業、年月或迴歸係數層級），沒有公司代號或個別董監資料，無法還原 TEJ 原始數值。

**English statement**　The empirical results use proprietary data from the Taiwan Economic Journal (TEJ), accessed through a university subscription (TEJ NEXT web export, December 1, 2026). The license does not permit redistribution, so neither the raw exports nor any firm- or insider-level derived files are included. Researchers at subscribing institutions can register for TEJ access with their institutional e-mail; others may contact TEJ (<https://www.tej.com.tw>) to purchase a license. `docs/tej_alternative.md` lists every table, field, period and row count needed. After placing the exported CSV files in `data/raw/tej/`, run `python main.py --tej` to reproduce all tables and figures. Without TEJ access, `python main.py --selftest` runs the full construction and analysis pipeline on simulated data.

### Details on each Data Source

報告使用的是表中最後一列（B）與第 12 列；第 1–11 列是路線 A 的公開來源。

| # | 資料 | 來源與端點（`config.yaml` → `sources`） | 程式 | 存放 | 隨包提供 |
|---|---|---|---|---|---|
| 1 | 上市股票每日收盤行情（全部） | 證交所 `rwd/zh/afterTrading/MI_INDEX`（`type=ALLBUT0999`） | `download_prices.py` | `data/raw/prices/twse/` | 否（程式下載） |
| 2 | 上櫃股票每日收盤行情 | 櫃買中心 `afterTrading/otc`（新版）／`stk_wn1430_result.php`（舊版） | 同上 | `data/raw/prices/tpex/` | 否 |
| 3 | 除權除息計算結果表 | 證交所 `exRight/TWT49U`；櫃買中心同名表（手動） | 同上 | `data/raw/prices/ex_rights/` | 否 |
| 4 | 發行量加權股價指數（日） | 證交所 `TAIEX/MI_5MINS_HIST` | 同上 | `data/raw/prices/taiex/` | 否 |
| 5 | 上市、上櫃公司基本資料（產業別） | 證交所 OpenAPI `t187ap03_L`、櫃買中心 OpenAPI `mopsfin_t187ap03_O` | `download_company_list.py` | `data/raw/company/` | 否 |
| 6 | 終止上市（櫃）公司名單 | 證交所 `company/suspendListing`；櫃買中心終止上櫃（手動） | `download_distress_lists.py` | `data/raw/distress/` | 否 |
| 7 | **董監事持股餘額明細**（逐人逐月：目前持股、設質股數） | 公開資訊觀測站（`mops_base` + `mops_pledge_endpoint`，逐公司逐月） | `download_mops_pledge.py` | `data/raw/pledge/<代號>/<YYYYMM>.html` | 否 |
| 8 | 資產負債表、綜合損益表彙總（季，2013Q1 起） | 公開資訊觀測站 `t163sb05`、`t163sb04` | `download_mops_financials.py` | `data/raw/financials/` | 否 |
| 9 | 財務危機事件（重整、跳票、紓困、全額交割等） | 公開資訊觀測站重大訊息、證交所／櫃買中心變更交易方法公告（人工整理） | 無（人工） | `data/manual/distress_events_manual.csv` | 否 |
| 10 | 全體上市公司董監設質總量（核對用） | 金管會每月新聞稿「上市（櫃）公司 X 年 X 月份董事監察人持股異動及設解質情形」 | 無（人工比對） | — | — |
| 11 | 無風險利率 | 中央銀行一年期定存牌告利率（月，手動） | 無（人工） | `data/manual/rf_monthly.csv` | 否（範本已附） |
| 12 | 股災事件月 | 作者整理，以 TEJ 加權指數月收盤核對 | 已附 | `data/manual/crash_events.csv` | 是 |
| B | （路線 B）TEJ NEXT 匯出檔：董監事持股狀況（逐人逐月）、日股價（未調整，17 檔）、調整後月股價、增減資、IFRS 資產負債（單季）、歸屬母公司淨利（累計）、公司基本資料（含市場別變更、危機事件、全額交割、下市日）、加權指數、五大銀行一年期定存利率 | 台灣經濟新報 TEJ NEXT（學校訂閱，網頁版手動匯出） | `import_tej.py` | `data/raw/tej/` | **否**（授權限制） |

**7. 董監持股與設質（最大的資料風險）**　這是本研究的核心資料。公開資訊觀測站只能逐公司逐月查詢，約 1,800 家 × 204 個月 ≈ 37 萬次請求；以 3 秒間隔需兩週以上，且可能被封鎖。`data/raw/MANUAL_DOWNLOAD.md` 第 2 節列出依序要先確認的省力替代（彙總報表、內部人設質解質公告、政府資料開放平臺逐月累積、縮小樣本）。金管會新聞稿已確認可讀：例如 115 年 4 月全體上市公司設質股數占董監持股 6.10%、占總發行股數 1.03%，設質比例為 0% 的公司 716 家（66.60%），≥50% 的 42 家（3.91%）；`clean_pledge.py` 產生 `pledge_aggregate_check.csv` 供逐月比對。

**8. 財務報表**　彙總報表自 2013Q1（IFRS）起；2010–2012 需另下載 IFRS 前格式，或把 `sample.start_month` 改為 2013-01。彙總表沒有現金科目，hazard 模型的 `cash_ta` 會自動移除（缺值超過 50% 的變數一律移除並記錄在 log）。

**9. 財務危機事件**　結果變數。`strict`＝非合併下市、聲請重整、跳票退票、銀行團紓困／債務協商、破產；`broad` 再加全額交割、停止買賣、淨值為負。這些公告只用來定義結果，不作為任何解釋變數。

**質押借款條件**　台灣沒有公開的逐筆質押借款資料（成數、維持率、質權人）。本資料包以假設值（成數 60%、維持率 130%）重建，並在 `pledge_terms` 的格點（成數 50／60／70% × 維持率 120／130／140%）做敏感度分析。追繳價只取決於「成數 × 維持率」，借款金額才取決於成數本身（見 `docs/codebook.md`）。

## Dataset list

| 檔案 | 來源 | 說明 | 提供 |
|---|---|---|---|
| `data/raw/prices/**`、`data/raw/company/`、`data/raw/distress/` | 1–6 | 原始 JSON／CSV，程式下載 | 否 |
| `data/raw/pledge/**` | 7 | 原始 HTML，程式下載 | 否 |
| `data/raw/financials/**` | 8 | 原始 HTML，程式下載 | 否 |
| `data/raw/tej/*.csv` | B | TEJ 匯出檔（路線 B） | **否**（授權限制） |
| `data/manual/crash_events.csv` | 12 | 股災事件月：主分析六次，2024-08 標 `use=0`；已核對 | 是 |
| `data/manual/*_TEMPLATE.csv` | 作者 | 人工檔範本（財務危機事件、無風險利率、質權人、集團、產業、下市公司） | 是 |
| `data/intermediate/*.csv` | 衍生 | 清理後資料（股價月資料、董監持股月資料、季財報、大盤、公司資料、事件） | **否**（含 TEJ 衍生資料；程式產生） |
| `data/final/*.csv` | 衍生 | 追繳指標、DD、集團連結、分析主檔 `firm_month_panel.csv` | **否**（含 TEJ 衍生資料；程式產生） |
| `output/tables/*.csv`、`output/figures/*.png`、`output/logs/` | 衍生 | 真實資料的彙總結果與執行紀錄 | 是（`hazard_oos_predictions.csv` 除外） |
| `output/robustness_breach_none/*.csv` | 衍生 | 跌破批次不重設的穩健性，彙總結果 | 是 |
| `output/selftest/output/**`、`output/selftest/logs/**` | 模擬 | 模擬資料上的完整結果（檔名與圖標題標示「模擬」） | 是 |
| `output/selftest/data/**` | 模擬 | 模擬的中間與分析資料（約 280 MB），`python main.py --selftest` 約 4 分鐘重新產生 | 否 |

各檔欄位定義見 `docs/codebook.md`。

## Computational requirements

### Software Requirements

- Python 3.11 以上（報告結果的執行環境：macOS、Apple M5、Python 3.12.16）
  - numpy 2.5.5、pandas 3.1.2、scipy 1.18.1、statsmodels 0.15.0、matplotlib 3.11.2、PyYAML 6.0.4
  - requests、lxml（下載與 HTML 解析）、tabulate（`summary.md`）
  - 下限版本列在 `requirements.txt`
- 不需商業軟體。圖表的中文字型依序尋找 Noto Sans CJK TC、PingFang TC、黑體-繁、Microsoft JhengHei、Arial Unicode MS；都沒有時中文會顯示為方框，請安裝 Noto Sans CJK。

### Controlled Randomness

- [x] 亂數種子設在 `config.yaml` 的 `analysis.seed`（20261128），用於 hazard 模型 AUC 差異的公司群集自助法（`code/04_analysis/estimators.py` 的 `auc_diff_bootstrap`）以及第三部分因果停止時間路徑賤賣模擬（`code/04_analysis/collateral_stress.py` 的 `run_model`，採對偶變數 20,000 條路徑）。模擬資料使用 `code/selftest/simulate.py` 的 `seed=20261128`。
- [ ] No pseudo random generator is used in the analysis described here.

### Memory, Runtime, Storage Requirements

#### Summary

重現分析所需時間（一般 2025 年筆電；資料已在 `data/intermediate/` 時）：

- [ ] <10 minutes
- [x] 10–60 minutes（自我測試不到 10 分鐘）
- [ ] 1–2 hours
- [ ] 2–8 hours
- [ ] 8–24 hours
- [ ] 1–3 days
- [ ] 3–14 days
- [ ] > 14 days

若含第一次下載（`--download`），董監持股逐公司逐月查詢約需兩週（> 14 days），股價約 8–12 小時。

所需儲存空間（含原始下載檔）：

- [ ] < 25 MBytes
- [ ] 25 MB – 250 MB
- [ ] 250 MB – 2 GB
- [x] 2 GB – 25 GB
- [ ] 25 GB – 2 TB
- [ ] > 2 TB

#### Details

兩種執行方式都在同一台 MacBook Air（Apple M5、16 GB RAM）上完成。真實資料（TEJ）樣本是 2,054 家公司、302,755 筆公司月，最高記憶體用量約 2.9 GB；模擬資料是 600 家公司＋20 家金融業、2009-01 至 2025-12，約 9.7 萬筆公司月。各步驟耗時取自 `output/logs/runtime.json` 與 `output/selftest/logs/runtime.json`：

| 步驟 | 程式 | 真實資料（秒） | 自我測試（秒） |
|---|---|---:|---:|
| 00_unit_estimators | `code/04_analysis/estimators.py --selftest` | — | 1.7 |
| 00_unit_call_prob | `code/03_construct/call_prob.py --selftest` | — | 0.5 |
| 00_unit_margin_call | `code/03_construct/margin_call.py --selftest` | — | 0.3 |
| 00_unit_merton_dd | `code/03_construct/merton_dd.py --selftest` | — | 0.5 |
| 00_simulate | `code/selftest/simulate.py` | — | 3.1 |
| 01_check_manual | `code/01_download/check_manual.py` | 0.3 | — |
| 03_margin_call | `code/03_construct/margin_call.py` | 136.2 | 68.1 |
| 03_merton_dd | `code/03_construct/merton_dd.py` | 4.1 | 1.8 |
| 03_links | `code/03_construct/build_links.py` | 5.4 | 0.6 |
| 03_firm_month | `code/03_construct/build_firm_month.py` | 16.0 | 4.2 |
| 04_call_prob_validation | `code/04_analysis/call_prob_validation.py` | 2.5 | 1.2 |
| 04_panel_fe | `code/04_analysis/panel_fe.py` | 48.1 | 10.3 |
| 04_crash_event_study | `code/04_analysis/crash_event_study.py` | 344.9 | 89.6 |
| 04_hazard_ews | `code/04_analysis/hazard_ews.py` | 75.1 | 11.6 |
| 04_collateral_stress | `code/04_analysis/collateral_stress.py` | 37.1 | 22.6 |
| 04_contagion | `code/04_analysis/contagion.py` | 5.4 | 1.5 |
| 05_tables_figures | `code/05_output/make_tables_figures.py` | 3.1 | 1.1 |
| 06_check_selftest | `code/selftest/check_results.py` | — | 0.3 |
| **合計** | `main.py`／`main.py --selftest` | **678.2** | **219.0** |

真實資料的計時從 `data/intermediate/` 開始；`--tej` 另需約 1 分鐘匯入 1.8 GB 的 TEJ 檔。`03_margin_call` 包含主結果與成數 × 維持率 9 組敏感度，各自計算追繳機率。

## Description of programs/code

| 程式 | 用途 |
|---|---|
| `main.py` | 主程式。依序執行下列步驟，寫出 `output/logs/<步驟>.log` 與 `runtime.json`，任一步失敗即停止。旗標：`--selftest`、`--download`、`--tej`。 |
| `run_all.sh` | 等同 `python main.py "$@"`。 |
| `config.yaml` | 所有期間、路徑、資料來源網址、質押條件假設、模型設定；程式不寫死數字。 |
| `code/utils.py` | 共用函式（設定、路徑、月份索引、標準化、縮尾）；`E_SELFTEST=1` 時所有路徑改指向 `output/selftest/`。 |
| `code/01_download/` | `download_company_list.py`、`download_prices.py`、`download_mops_pledge.py`、`download_mops_financials.py`、`download_distress_lists.py`：下載原始檔，已存在即跳過，可中斷續跑；`_http.py` 統一處理快取、重試與間隔；`check_manual.py` 檢查人工檔格式。 |
| `code/02_clean/` | `clean_prices.py`（日資料 → 月資料、除權股數調整、波動度、Amihud）、`clean_pledge.py`（HTML → 董監 × 月，並輸出總量核對）、`clean_financials.py`（累計值 → 單季 → 近四季）、`clean_events.py`（合併人工與自動的財務危機事件）、`import_tej.py`（路線 B：TEJ 匯出檔 → 同樣的中間檔格式）。 |
| `code/03_construct/call_prob.py` | 追繳機率公式：月底跌破（常態）與期間內觸及（布朗運動首次通過），事前參數與條件於大盤報酬的參數。`--selftest` 以蒙地卡羅檢查。 |
| `code/03_construct/margin_call.py` | 逐董監分批追蹤質押，算追繳價、跌破與接近股數、DMC、跌幅格點；以 `call_prob.py` 算每批的追繳機率並加總到公司月，同時記錄同一組批次下個月的實現值；存下基準月與股災前一月的逐批快照（`margin_call_tranches.csv`）；另輸出成數 × 維持率格點的敏感度檔。`--selftest` 以手算例子檢查。 |
| `code/03_construct/merton_dd.py` | 月度 Bharath–Shumway DD，財報以公告落後對齊。`--selftest` 檢查公式。 |
| `code/03_construct/build_links.py` | 以法人董監交叉任職（union-find）推估集團；`group_override.csv` 存在時改用之。 |
| `code/03_construct/build_firm_month.py` | 合併成分析主檔，產生曝險、控制變數、未來 DD、財務危機旗標（吸收狀態）。 |
| `code/04_analysis/estimators.py` | 估計式：多維固定效果 OLS（交替投影）與一維／二維群集標準誤、Wald 檢定、堆疊事件研究、堆疊三重差分、群集 logit、AUC、Brier、前 10% 捕捉率、群集自助法 AUC 差異。`--selftest` 以已知真值檢查。 |
| `code/04_analysis/call_prob_validation.py` | 第一部分：追繳機率的校準（公司層級 AUC、Brier、十分位；借款層級實際／預期，股災與平常月份分開）與市場層級指數。 |
| `code/04_analysis/panel_fe.py` | 第二部分：M6（預期跌破股數占比）、M6b（另控制 DD）、M7（依追繳機率分組），H＝1、3、6、12 個月；公司與產業 × 月固定效果，公司與月雙向群集；成數 × 維持率敏感度。附錄 A：M1–M5。 |
| `code/04_analysis/collateral_stress.py` | 第三部分：以追繳機率模型做大盤下跌 10–40% 情境、賤賣回饋（λ 格點）、壓力波動度（σ × 1.5）、確定性對照、產業別、質權人別（選用）、歷史回測。 |
| `code/04_analysis/crash_event_study.py` | 附錄 B：股災月（手動或自動偵測）、只看股災的堆疊事件研究與三重差分、預測跌破曝險。 |
| `code/04_analysis/contagion.py` | 附錄 C：集團與產業同儕新跌破 → 自身 ΔDD，含領先期安慰劑。 |
| `code/04_analysis/hazard_ews.py` | 附錄 D：三種財務危機定義的樣內 hazard 與擴張視窗樣本外預測。 |
| `code/05_output/make_tables_figures.py` | 圖 1–6 與 `summary.md`。 |
| `code/selftest/simulate.py`、`check_results.py` | 產生已知效果的模擬資料（中間檔格式），並檢查 17 項結果是否還原這些效果。 |

### License for Code

程式碼採 MIT License，見 [LICENSE.txt](LICENSE.txt)。

## Instructions to Replicators

1. 安裝 Python 3.11 以上，並在資料包根目錄執行 `pip install -r requirements.txt`。
2. **先跑自我測試**（不需網路、不需任何資料，約 3–8 分鐘）：
   ```bash
   python main.py --selftest
   ```
   結果在 `output/selftest/`，最後一步 `06_check_selftest` 列出 17 項檢查。
3. **準備 TEJ 資料（重現報告結果）**：依 `docs/tej_alternative.md` 匯出 9 種檔案，放到 `data/raw/tej/`，以該文件的列數與期間核對，再核對 `config.yaml` 的 `tej` 欄位對照，然後執行：
   ```bash
   python main.py --tej
   ```
   結果寫到 `output/tables/` 與 `output/figures/`，會覆蓋隨附的彙總結果；可用 `git diff --stat output/` 比較差異。
4. **人工檔**：`data/manual/crash_events.csv` 已附，並以 TEJ 加權指數月收盤核對（六次股災，2024-08 只作參考；刪除此檔則改用自動偵測）。其餘人工檔都是選用，路線 B 不需要。
5. 資料備妥後，之後只需 `python main.py`（從 `data/intermediate/` 跑建構與分析）。

沒有 TEJ 授權時的替代做法是路線 A：`python main.py --download`（公開資料，未經實測）。第一次執行前請先讀 `data/raw/MANUAL_DOWNLOAD.md`，特別是第 2 節（董監持股）與第 4 節（財務危機事件需人工整理），並整理 `distress_events_manual.csv` 與 `rf_monthly.csv`。

**樣本市場**：`config.yaml` 的 `sample.markets` 決定樣本，`[TWSE, TPEx]`（預設，主樣本）、`[TWSE]`（只做上市，穩健性）或 `[TPEx]`（只做上櫃）。它同時影響下載範圍（行情、董監持股、財報）與分析主檔；分析主檔以逐月市場別篩選，上櫃轉上市的公司只計入上市期間（TEJ 路線以首次掛牌市場與市場變更紀錄回推逐月市場別）。只做上市時，董監持股的查詢約由 37 萬次降為 22 萬次；請在 `delisted_firms.csv` 加 `market` 欄，避免漏掉或多查下市公司。

`main.py` 設定 `OPENBLAS_NUM_THREADS=1`、`VECLIB_MAXIMUM_THREADS=1` 與 `PYTHONHASHSEED=0`，讓不同機器的數值結果一致。

## List of tables and programs

真實資料（TEJ）的輸出在 `output/tables/` 與 `output/figures/`；模擬資料的同名輸出在 `output/selftest/output/`，圖檔名以 `SIMULATED_` 開頭。下表路徑省略 `output/`。

| 報告中的表／圖 | 程式 | 輸出檔 | 備註 |
|---|---|---|---|
| 圖 1 質押、接近斷頭與已跌破公司比例 | `make_tables_figures.py` | `figures/fig1_pledge_aggregate.png` | 讀 `data/final/margin_call_monthly.csv` |
| 第一部分：追繳機率校準 | `call_prob_validation.py` | `tables/call_prob_summary.csv`、`call_prob_calibration.csv` | 四種版本 |
| 第一部分：追繳機率指數 | `call_prob_validation.py`、`make_tables_figures.py` | `tables/call_prob_index.csv`、`figures/fig6_call_prob_index.png` | |
| 第二部分：追繳機率與未來 DD 變動 | `panel_fe.py` | `tables/panel_fe.csv`（M6、M6b）、`panel_fe_callprob_bins.csv`（M7） | × H |
| 第二部分：成數 × 維持率敏感度 | `panel_fe.py` | `tables/panel_fe_sensitivity.csv` | 9 組 |
| 第三部分：擔保品壓力測試 | `collateral_stress.py` | `tables/stress_scenarios.csv`、`stress_by_industry.csv`、`stress_by_pledgee.csv`（選用） | `method`、`lambda`、`vol_mult` |
| 第三部分：壓力情境圖 | `make_tables_figures.py` | `figures/fig4_stress.png` | |
| 第三部分：歷史回測 | `collateral_stress.py` | `tables/stress_backtest.csv` | |
| 穩健性：跌破批次維持原追繳價、不重設（報告附錄表 B7） | 同一套程式，`config.yaml` 的 `pledge_terms.breach_resolution` 改為 `none` 後執行 `python main.py --tej` | `output/robustness_breach_none/*.csv`（只含彙總表，不含公司層級資料） | |
| 報告附錄表 B10：門檻衡量的對照（接近／已跌破與 DD） | `panel_fe.py` | `tables/panel_fe.csv`（M1–M5）、`panel_fe_dmc_bins.csv`、`figures/fig2_dmc_bins.png` | |
| 報告附錄表 B11：股災事件研究 | `crash_event_study.py` | `tables/event_study_pooled.csv`、`event_study_path.csv`、`crash_events_detected.csv`、`figures/fig3_event_study_dd.png` | |
| 集團傳染（報告未列表，見研究限制第 7 點） | `contagion.py` | `tables/contagion.csv` | 含安慰劑 |
| 財務危機預警（報告未列表，見研究限制第 7 點） | `hazard_ews.py` | `tables/hazard_insample.csv`、`hazard_oos_metrics.csv`、`hazard_oos_predictions.csv`、`figures/fig5_roc.png` | `hazard_oos_predictions.csv` 是公司層級資料，不隨資料包提供 |
| 摘要 | `make_tables_figures.py` | `tables/summary.md` | |
| 自我測試報告 | `check_results.py` | `output/selftest/logs/06_check_selftest.log` | 17 項 |

## Known limitations

- **路線 A 下載程式未經實測**：所有網址與欄位名稱依過去格式撰寫（見 `docs/data_sources.md`）。公開資訊觀測站 2025 年改版，`mops_base` 與端點名稱可能需要修改。
- **董監持股請求量**：見資料來源 7。若無法批次取得，優先考慮 TEJ（路線 B）或縮小樣本。
- **質押條件是假設值**：沒有逐筆成數、維持率與質權人資料，追繳線有衡量誤差，會使第二、三部分的係數偏向零；敏感度格點只能部分處理。
- **追繳機率模型的假設**：模型假設股價對數報酬為常態、連續監控。實務以每日收盤判斷，且股價有厚尾，因此機率最高的十分位會高估觸及機率；事前版本在股災月份低估跌破借款（波動度在股災時上升）。壓力測試的波動度倍數 1.5 是以六次股災的回測選的，屬樣本內校準。賤賣參數 λ 沒有估計，只以格點報告。
- **校準結果有機械成分**：追繳線本身由同一份股價推得，因此「只用距離」的 AUC 已經很高，波動度帶來的額外區辨力有限；模型的主要價值在於把距離換成可加總、可校準的機率與借款金額。
- **股災設計的選擇問題**：「接近斷頭」的曝險本身由過去股價下跌形成，只看股災的事件研究有顯著的事前趨勢，因此主要設計是三重差分（相對安慰劑事件）。各設計的事前趨勢檢定列在 `event_study_pooled.csv` 的 `pretrend_p` 欄，解讀時應一併參考。
- **狀態相依交乘項不作為識別依據**：`panel_fe.py` 的 M4（接近斷頭 × 未來大盤報酬）在不同模擬設定下符號不穩定，反映的是 DD 對大盤報酬的敏感度本身與「接近斷頭」的機械相關，只列為探索性結果；狀態相依的證據以股災三重差分（報告附錄表 B11）為準。
- **樣本外 AUC 檢定力低**：財務危機事件少（上市櫃每年約十幾到幾十件），樣本外 AUC 差異的檢定力有限；`hazard_oos_metrics.csv` 同時列出樣內 Wald 檢定（`insample_wald_p_added`）。
- **集團推估**：以法人董監交叉任職推得的集團會漏掉以自然人為核心的集團；有 TEJ 集團代碼時請放入 `group_override.csv`（同屬授權資料，`.gitignore` 已排除）。
- **財報期間**：彙總報表自 2013 年起，2010–2012 需另外處理或延後起點。
- **樣本期間的頭尾**：資料期間 2009-01 至 2025-12，2009 年只作 burn-in。資料第一個月已存在的質押以 2009 年初股價推估參考價，當時接近金融海嘯低點，這些舊質押的追繳價偏低，樣本初期的追繳壓力會被低估；穩健性可把 `sample.start_month` 延後到 2011-01（代價是 2011-08 股災的事前窗口不足而被排除）。尾端：違約結果需要未來 12 個月，2025 年的公司月右設限、設為缺值，hazard 模型實際只到 2024-12；2025-03 股災只有事件後 9 個月。

## References

資料來源

- 臺灣證券交易所。「每日收盤行情」「除權除息計算結果表」「發行量加權股價指數歷史資料」「終止上市公司」。<https://www.twse.com.tw>（端點見 `config.yaml`）。
- 臺灣證券交易所 OpenAPI。「上市公司基本資料」t187ap03_L。<https://openapi.twse.com.tw>。
- 證券櫃檯買賣中心。「上櫃股票每日收盤行情」與 OpenAPI「上櫃公司基本資料」。<https://www.tpex.org.tw>。
- 公開資訊觀測站。「董監事持股餘額明細資料」「彙總報表：資產負債表、綜合損益表」「重大訊息」。<https://mops.twse.com.tw>。
- 金融監督管理委員會。2026。「上市公司 115 年 4 月份董事監察人持股異動及設解質情形」新聞稿，2026-06-29。<https://www.fsc.gov.tw>。
- 中央銀行。「五大銀行平均存放款利率」。<https://www.cbc.gov.tw>。
- 台灣經濟新報（TEJ）。2026。TEJ Company、TEJ Equity 與 TEJ IFRS 財務資料庫（2009–2025），TEJ NEXT，2026-12-01 匯出（訂閱資料）。<https://www.tej.com.tw>。

方法

- Bharath, Sreedhar T., and Tyler Shumway. 2008. "Forecasting Default with the Merton Distance to Default Model." *Review of Financial Studies* 21 (3): 1339–1369.
- Cameron, A. Colin, Jonah B. Gelbach, and Douglas L. Miller. 2011. "Robust Inference With Multiway Clustering." *Journal of Business & Economic Statistics* 29 (2): 238–249.
- Greenwood, Robin, Augustin Landier, and David Thesmar. 2015. "Vulnerable Banks." *Journal of Financial Economics* 115 (3): 471–485.
- Merton, Robert C. 1974. "On the Pricing of Corporate Debt: The Risk Structure of Interest Rates." *Journal of Finance* 29 (2): 449–470.
- Shumway, Tyler. 2001. "Forecasting Bankruptcy More Accurately: A Simple Hazard Model." *Journal of Business* 74 (1): 101–124.

其他文獻列在研究報告的參考文獻。

## Acknowledgements

本 README 依 Social Science Data Editors 範本撰寫（<https://social-science-data-editors.github.io/template_README/>）。
