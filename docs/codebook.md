# 變數說明（codebook）

## 清理後中間資料（data/intermediate/，由 02_clean 或 import_tej.py 產生；自我測試由 simulate.py 產生）

| 檔案 | 單位 | 欄位 |
|---|---|---|
| `prices_monthly.csv` | 公司 × 月 | `firm`、`month`（YYYY-MM）、`close`（月底收盤，元）、`avg_close`（月平均收盤）、`min_close`、`share_factor`（累積股數調整倍數，只含除權）、`ret`（含息月報酬）、`sigma_e`（月底過去 250 日年化波動度）、`volume`（月成交股數）、`value`（月成交金額，元）、`illiq`（Amihud，\|r\|／成交金額 × 10⁹ 的月平均） |
| `pledge_monthly.csv` | 董監 × 月 | `firm`、`month`、`holder`（姓名或法人名稱）、`role`（職稱）、`shares_held`（目前持股，股）、`shares_pledged`（設質股數，股） |
| `financials_quarterly.csv` | 公司 × 季 | `firm`、`quarter`（2020Q1）、`current_liab`、`noncurrent_liab`、`total_liab`、`total_assets`、`equity`、`net_income_ttm`、`cash`（新臺幣千元）、`shares_out`（股） |
| `market_monthly.csv` | 月 | `month`、`mkt_close`（加權指數）、`mkt_ret`、`rf`（年化小數） |
| `firm_info.csv` | 公司 | `firm`、`name`、`market`（TWSE／TPEx）、`industry` |
| `distress_events.csv` | 事件 | `firm`、`event_date`、`event_type`、`source` |

## data/final/margin_call_monthly.csv（公司 × 月，margin_call.py）

| 變數 | 定義 |
|---|---|
| `shares_held`、`shares_pledged` | 全體董監持股、設質股數 |
| `pledge_ratio` | 設質股數／董監持股（即 TEJ「董監質押比率」） |
| `loan` | 推估質押借款＝Σ 各批 成數 × 設質參考價 × 股數（元） |
| `coll` | 擔保品現值＝設質股數 × 月底股價 |
| `breach`、`near` | 已跌破追繳線、距追繳線 20% 以內的設質股數 |
| `dmc_wavg` | 斷頭價距離：Σ 各批 log(P／P_call) × 市值權重；< 0 代表平均已跌破 |
| `breach_if_XX`、`loan_if_XX` | 若股價再跌 XX%（0–60%，每 5%）會跌破追繳線的設質股數與對應借款 |
| `new_breach` | 本月由未跌破轉為跌破（1／0） |
| `loan_ok`、`sh_ok` | 月底尚未跌破追繳線的批次的借款與設質股數 |
| `e_close1`、`e_touch1`、`e_touch3` | 預期跌破借款（元）：Σ 未跌破批次 借款 × 機率。close1＝下個月底收盤低於追繳價，touch1／touch3＝未來 1／3 個月內曾觸及（布朗運動首次通過機率，見 `call_prob.py`）；事前參數只用本月底的 250 日波動度 `sigma_e` |
| `es_close1`、`es_touch1`、`es_touch3` | 同上，以設質股數加權（預期跌破股數，已乘 `share_factor`） |
| `e_close1_c`、`e_touch1_c` | 條件於下個月實際大盤報酬的預期跌破借款（ν＝β·ln(1＋r_M)－s_id²／2，s_id 為扣除大盤後的個股特有波動，下限 0.5 倍總波動）；只供事後驗證與壓力測試引擎使用，不是事前預測 |
| `pmax_close1`、`pmax_touch1`、`pmax_touch3`（`_c`） | 公司層級機率：各批機率的最大值（同一公司各批面對同一股價，最近追繳線的一批最先跌破） |
| `pend1`、`obs1` | 本月底有未跌破批次、要在下個月驗證的**董監人數**；其中下個月確實有觀察（股價連續且董監仍在名單內）的人數 |
| `pend1_c`、`obs1_c` | 同上，進一步限於具有有效 `beta` 與下月大盤報酬者（供條件版校準精確篩選，避免浮點下溢為 0 被誤刪） |
| `r_close1`、`r_touch1` | 實現值：上述批次中下個月月底跌破／月內最低收盤觸及追繳價的借款（元），批次以本月底的狀態固定，不受下個月設質變動影響 |
| `ry_close1`、`ry_touch1` | 公司層級實現值：任一批跌破＝1 |
| `ep_close1`、`ep_touch1`（`_c`） | 與實現值同一組批次的預期借款（只算 `obs1` 內的批次），供校準比較 |
| `dmin` | 未跌破批次中最小的斷頭價距離 log(P／P_call)（只用距離、不用波動度的對照指標） |

跌破後的處理由 `config.yaml` 的 `pledge_terms.breach_resolution` 決定：`topup_cure`（主結果）讓新增設質先補已跌破的批次、解質先沖銷已跌破的批次，連續 `cure_months`（3）個月跌破未沖銷則以現價重設；`none`（穩健性）讓跌破批次維持原追繳價直到解質。

追繳價只取決於「成數 × 維持率」的乘積（P_call＝維持率 × 成數 × 設質價），借款金額才取決於成數本身；
敏感度格點（`margin_call_sensitivity.csv`）中乘積相同的組合，跌破股數相同。

## data/final/margin_call_tranches.csv（批次快照，margin_call.py）

最新一個月與每次股災前一個月的逐批質押（於 `cure_months` 逾期重設之後存檔）：`firm`、`holder`、`month`、`p_call`（追繳價，股數調整基準）、`shares_adj`（設質股數，已調整）、`loan`、`p_now`（月底收盤，股數調整基準）、`share_factor`。壓力測試與歷史回測以這份快照逐批計算。本檔由 TEJ 資料推得，不隨資料包散布。

## data/final/dd_monthly.csv（merton_dd.py）

`E`（市值，千元）、`F`（違約點＝流動負債＋0.5 × 非流動負債）、`sigma_e`、`ret_12m`、`dd`、`pd_merton`，以及當月可得的最近一季財報欄位。

## data/final/firm_links.csv（build_links.py）

`firm`、`year`、`group_id`（以法人董監交叉任職推得的集團）、`group_size`、`industry`。

## data/final/firm_month_panel.csv（build_firm_month.py，分析主檔）

| 變數 | 定義 |
|---|---|
| `pledge_shout`、`near_call_shout`、`breach_shout`、`insider_shout` | 設質、接近追繳線、已跌破、董監持股的股數占流通股數 |
| `pbr_XX` | 若再跌 XX% 會跌破的股數占流通股數 |
| `ecall3_shout` | 追繳機率模型的主要曝險：（已跌破股數＋未來 3 個月內預期觸及追繳線的設質股數）／流通股數 |
| `ecall1_shout` | 同上，改用下個月底跌破的機率 |
| `pfirm3` | 公司層級 3 個月內觸及追繳線的機率；已有批次跌破者為 1，無質押者為 0 |
| `breach_max6` | 過去 6 個月（含本月）`breach_shout` 最大值 |
| `breach_to_volume` | 已跌破股數／當月成交股數（強制賣出壓力） |
| `dmc_bin` | none（無質押）、breached（< 0）、d00_10、d10_25、d25p |
| `log_mcap`、`leverage`、`roa`、`cash_ta`、`ret_12m_ex`、`beta`、`illiq` | 控制變數：log 市值、F／(E+F)、近四季淨利／資產、現金／資產、過去 12 個月超額報酬、36 個月 beta（至少 12 個月）、Amihud |
| `dd_fH`、`d_dd_fH` | H 個月後的 DD、DD 變動（H＝1、3、6、12） |
| `d_insider_shout`、`d_pledge_shout` | 董監持股、設質股數占比的月變動（強制賣出的機制變數） |
| `alive_{strict,broad,pd}` | 尚未發生該定義的財務危機（1） |
| `distress_{strict,broad,pd}_f12` | 未來 12 個月內發生財務危機（0／1）；結果視窗超出資料最後一個月者為缺值（右設限） |
| `group_id`、`group_size` | 集團 |

## output/tables/（主要輸出）

| 檔案 | 內容 |
|---|---|
| `call_prob_summary.csv`、`call_prob_calibration.csv`、`call_prob_bgk_check.csv` | 第一部分：追繳機率模型校準（事前／條件於大盤 × 月底跌破／月內觸及；AUC、Brier、借款實際／預期、股災與平常月份、十分位校準、BGK 每日離散監控修正對照） |
| `call_prob_index.csv` | 市場層級追繳機率指數：每月預期 1／3 個月內觸及追繳線的借款與占全部質押借款比例、月底已跌破借款、實現值 |
| `panel_fe.csv`（`model`＝M6_call_prob、M6b_call_prob_dd、M6b_win1、M7_call_prob_bins）、`panel_fe_callprob_bins.csv`、`panel_fe_sensitivity.csv`（`term`＝ecall3_shout_z） | 第二部分：追繳機率與未來 ΔDD（含 1% 縮尾穩健性） |
| `stress_scenarios.csv`（`method`＝model／deterministic，`lambda`，`vol_mult`；金額欄位 `*_bn` 單位為新臺幣十億元＝10 億元）、`stress_baseline_zero.csv`、`stress_by_industry.csv`、`stress_backtest.csv` | 第三部分：以追繳機率模型做壓力測試、因果停止時間路徑賤賣回饋（λ 格點）、壓力波動度（× 1.5）、對數常態期望缺口、歷史回測（註：`pledge_by_year.csv` 的 `loan_bn` 單位為億元＝10⁸ 元） |
| `panel_fe.csv`（M1–M5）、`panel_fe_dmc_bins.csv` | 報告附錄表 B10（門檻衡量的對照：接近／已跌破） |
| `crash_events_detected.csv`、`event_study_path.csv`、`event_study_pooled.csv` | 報告附錄表 B11（股災事件研究；`design`：crash_only／ddd） |
| `contagion.csv` | 集團傳染（報告未列表，見研究限制第 7 點） |
| `hazard_insample.csv`、`hazard_oos_metrics.csv`、`hazard_oos_predictions.csv` | 財務危機預警（報告未列表，見研究限制第 7 點） |
| `summary.md` | 摘要 |
