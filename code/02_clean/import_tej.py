"""TEJ NEXT 匯出檔 → data/intermediate/*.csv（與公開資料路線相同格式），取代 01 下載與 02 清理。

欄位對應在 config.yaml 的 tej 區塊（2026-12 以實際匯出檔表頭核對）。所有檔以字串讀入（保留代碼前導 0）。
處理重點：
1. 公司範圍：只留四碼普通股代碼（排除 0 開頭的 ETF、六碼的證券商與存託憑證、名稱帶 -DR 的 TDR）。
   逐月市場別由公司基本資料的首次掛牌市場、前一／二／三次變更市場與下市日回推（TSE→TWSE、OTC→TPEx，
   興櫃、創櫃、創新板、公開發行與下市後皆不列入），上櫃轉上市的公司只在上市後算上市。
2. 董監質押：只留類別代碼 1（董事、監察人）與 8（法人代表人），排除「_」開頭的合計列；同一法人董事有幾席
   代表人就重複幾列，以「持有人全名」去重。持股與質押用「總持股」「總質押」（含信託），千股換成股。
3. 股價：未調整日價。股數調整因子 share_factor 只累積股票股利、減資與面額變更（增減資檔），事件日取除權日
   當天或之後第一個有成交的交易日（減資期間停止交易、價格沿用）。日報酬只用有成交的日子，並以 share_factor
   調整；超過當時漲跌幅限制（2015-06 以前 7%，之後 10%）的日報酬視為調整誤差設為缺值。現金股利沒有調整，
   除息日的跌幅留在日報酬中（對 250 日波動度的影響很小，README 已註明）。月報酬改用 TEJ 調整後月收盤價（總報酬）。
4. 財報：資產負債為單季時點值（千元）；淨利為年初至今累計，近四季＝本季累計＋去年全年－去年同季累計。
5. 財務危機事件：公司基本資料只有最新一筆危機事件，只取 Y 類；全額交割起日補「全額交割」；上市櫃期間下市者，
   下市前 3 年內有全額交割、Y 類事件或 Q 類掏空／財報遲交／虧損逾半者記為「下市_非合併」，其餘記為
   「下市_非財務」（多為合併、私有化）。分類清單另寫到 data/intermediate/tej_delisting_review.csv 供人工核對。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import get_logger, load_config, path  # noqa: E402

log = get_logger("import_tej")
TEJ_MARKET = {"TSE": "TWSE", "OTC": "TPEx"}          # 其餘（ROTC 興櫃、GISA 創櫃、TIB 創新板、PUB、UNPUB）不列入
STOCK = r"[1-9]\d{3}"                                 # 四碼普通股；0 開頭為 ETF／受益憑證


def tej_file(name: str) -> Path:
    f = path("raw") / "tej" / name
    if not f.exists():
        raise SystemExit(f"找不到 {f}；請把 TEJ 匯出檔放到 data/raw/tej/（見 docs/tej_alternative.md）")
    return f


def read(spec: dict, f: Path | None = None, **kw) -> pd.DataFrame:
    """依 config 的欄位對應讀檔並改成本資料包的欄名。"""
    f = f or tej_file(spec["file"])
    head = pd.read_csv(f, dtype=str, encoding="utf-8-sig", nrows=0)
    strip = {c.strip(): c for c in head.columns}
    miss = [v for v in spec["columns"].values() if v not in strip]
    if miss:
        raise SystemExit(f"{f.name} 缺少欄位 {miss}；現有欄位 {list(strip)[:30]}")
    use = {strip[v]: k for k, v in spec["columns"].items()}
    d = pd.read_csv(f, dtype=str, encoding="utf-8-sig", usecols=list(use), **kw)
    return d.rename(columns=use) if not kw.get("chunksize") else d


def num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.replace(",", "").str.strip(), errors="coerce")


def ym(s: pd.Series) -> pd.Series:
    """'200901'、'20090105'、'2009/01/05' → '2009-01'。"""
    x = s.astype(str).str.replace(r"\D", "", regex=True)
    return x.str[:4] + "-" + x.str[4:6]


def to_date(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s.astype(str).str.replace(r"\D", "", regex=True), format="%Y%m%d", errors="coerce")


# ---------------------------------------------------------------- 公司、市場別、危機事件
def market_history(co: pd.DataFrame) -> pd.DataFrame:
    """每家公司的市場別變更點：firm, date, market（None＝不在上市櫃）。"""
    rows = []
    for k in ["first", "chg3", "chg2", "chg1"]:
        dc, mc = (f"{k}_date", f"{k}_market") if k == "first" else (f"{k}_date", k)
        rows.append(pd.DataFrame({"firm": co["firm"], "date": to_date(co[dc]), "raw": co[mc]}))
    gone = co["market_now"].isin(["UNPUB", "PUB"]) & co["delist_date"].notna()
    rows.append(pd.DataFrame({"firm": co.loc[gone, "firm"], "date": to_date(co.loc[gone, "delist_date"]), "raw": "DELIST"}))
    h = pd.concat(rows).dropna(subset=["date", "raw"])
    h["market"] = h["raw"].map(TEJ_MARKET)
    # 沒有任何掛牌紀錄、但現在是上市或上櫃（極少數）→ 以最近上市日之前就在該市場處理
    return h.sort_values(["firm", "date"]).drop_duplicates(["firm", "date"], keep="last")[["firm", "date", "market"]]


def monthly_market(fm: pd.DataFrame, hist: pd.DataFrame) -> pd.Series:
    """fm：firm, month → 該月月底的市場別。"""
    x = fm[["firm", "month"]].copy()
    x["date"] = pd.PeriodIndex(x["month"], freq="M").to_timestamp(how="end").normalize()
    x["_i"] = np.arange(len(x))
    out = pd.merge_asof(x.sort_values("date"), hist.sort_values("date"), on="date", by="firm", direction="backward")
    return out.sort_values("_i")["market"].to_numpy()


def import_company(cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    tj = cfg["tej"]
    co = read(tj["info"])
    co["firm"] = co["firm"].str.strip()
    co = co[co["firm"].str.fullmatch(STOCK)].copy()
    hist = market_history(co)
    ind = co["industry"].fillna(co["industry_old"]).fillna("")      # 已下市公司沒有現行產業別，改用 TSE 舊產業別
    co["industry_clean"] = ind.str.replace(r"^[A-Z]\w*\s+", "", regex=True).str.strip()
    co.loc[co["name"].str.endswith("-DR", na=False), "industry_clean"] = "存託憑證"
    last_mkt = hist.dropna(subset=["market"]).groupby("firm")["market"].last()
    info = pd.DataFrame({"firm": co["firm"], "name": co["name"], "name_full": co["name_full"],
                         "market": co["firm"].map(last_mkt), "industry": co["industry_clean"]})
    ev = distress_events(co, hist, cfg)
    return info, hist, ev


def distress_events(co: pd.DataFrame, hist: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    dc = cfg["tej"]["distress"]
    rows = []
    y = co[co["crisis_class"].eq("Y") & co["crisis_type"].isin(dc["y_type_map"])]
    rows.append(pd.DataFrame({"firm": y["firm"], "date": to_date(y["crisis_date"]),
                              "event_type": y["crisis_type"].map(dc["y_type_map"]), "source": "TEJ 危機事件（Y 類）"}))
    for k in ["ft1", "ft2", "ft3"]:
        rows.append(pd.DataFrame({"firm": co["firm"], "date": to_date(co[k]), "event_type": "全額交割",
                                  "source": "TEJ 全額交割起日"}))
    # 下市：只看下市前一天在上市櫃的公司
    dl = co[co["market_now"].isin(["UNPUB", "PUB"]) & co["delist_date"].notna()].copy()
    dl["date"] = to_date(dl["delist_date"])
    before = pd.merge_asof(dl[["firm", "date"]].assign(d0=dl["date"] - pd.Timedelta(days=1)).sort_values("d0"),
                           hist.rename(columns={"date": "d0"}).sort_values("d0"), on="d0", by="firm")
    dl = dl.merge(before[["firm", "market"]], on="firm", how="left")
    dl = dl[dl["market"].notna()].copy()
    win = pd.Timedelta(days=round(365.25 * dc["delisting_window_years"]))
    ft = pd.concat([to_date(dl[k]) for k in ["ft1", "ft2", "ft3"]], axis=1).max(axis=1)
    cd = to_date(dl["crisis_date"])
    near = (cd >= dl["date"] - win) & (cd <= dl["date"] + pd.Timedelta(days=31))
    dl["ev_fulltrade"] = ft.notna() & (ft >= dl["date"] - win)
    dl["ev_y"] = dl["crisis_class"].eq("Y") & near
    dl["ev_q"] = dl["crisis_class"].eq("Q") & dl["crisis_type"].isin(dc["delisting_q_types"]) & near
    distress = dl[["ev_fulltrade", "ev_y", "ev_q"]].any(axis=1)
    dl["event_type"] = np.where(distress, "下市_非合併", "下市_非財務")
    rows.append(pd.DataFrame({"firm": dl["firm"], "date": dl["date"], "event_type": dl["event_type"],
                              "source": "TEJ 下市日期（" + dl["market"] + "）"}))
    keep = ["firm", "name", "market", "delist_date", "event_type", "ev_fulltrade", "ev_y", "ev_q", "crisis_date",
            "crisis_class", "crisis_type"]
    dl[keep].sort_values("delist_date").to_csv(path("intermediate") / "tej_delisting_review.csv", index=False)
    ev = pd.concat(rows, ignore_index=True).dropna(subset=["date"])
    ev["event_date"] = ev["date"].dt.strftime("%Y-%m-%d")
    log.info("上市櫃期間下市 %d 家：財務因素 %d、非財務（多為合併、私有化）%d；清單見 tej_delisting_review.csv",
             len(dl), distress.sum(), (~distress).sum())
    return ev[["firm", "event_date", "event_type", "source"]].drop_duplicates()


# ---------------------------------------------------------------- 董監質押
def import_pledge(cfg: dict, hist: pd.DataFrame) -> pd.DataFrame:
    sp = cfg["tej"]["pledge"]
    cols = sp["columns"]
    keep_cat = set(map(str, sp["keep_categories"]))
    parts, n_raw = [], 0
    for ch in read(sp, chunksize=sp.get("chunksize", 2_000_000)):
        ch.columns = [c.strip() for c in ch.columns]
        ch = ch.rename(columns={v: k for k, v in cols.items()})
        n_raw += len(ch)
        ch["firm"] = ch["firm"].str.strip()
        ch = ch[ch["firm"].str.fullmatch(STOCK) & ch["category"].isin(keep_cat)
                & ~ch["holder_display"].fillna("").str.startswith("_")]
        ch = ch.assign(month=ym(ch["month"]), shares_held=num(ch["shares_held"]), shares_pledged=num(ch["shares_pledged"]),
                       holder_corp=(ch["category"].eq("1") & ch["id_code"].eq("-")).astype(int))
        parts.append(ch[["firm", "month", "holder", "role", "holder_corp", "shares_held", "shares_pledged"]])
    p = pd.concat(parts, ignore_index=True)
    del parts
    # 持有人全名去掉公司型態字樣與空白，避免同一法人前後期寫法不同而被當成不同人
    p["holder"] = (p["holder"].fillna("").str.replace(r"股份有限公司|有限公司|\(股\)|（股）|\s|　", "", regex=True)
                   .str.strip())
    p = p[p["holder"] != ""]
    n0 = len(p)
    p = (p.sort_values(["firm", "month", "holder", "shares_pledged"], ascending=[True, True, True, False])
         .drop_duplicates(["firm", "month", "holder"]))
    log.info("董監質押：原始 %d 列 → 董監與法人代表 %d 列 → 法人董事多席去重後 %d 列", n_raw, n0, len(p))
    mult = sp.get("unit_multiplier", 1)
    p[["shares_held", "shares_pledged"]] = p[["shares_held", "shares_pledged"]].fillna(0) * mult
    over = p["shares_pledged"] > p["shares_held"]
    if over.any():
        log.warning("質押股數大於總持股 %d 列，質押截為總持股", over.sum())
        p.loc[over, "shares_pledged"] = p.loc[over, "shares_held"]
    p["market"] = monthly_market(p, hist)
    n1 = len(p)
    p = p[p["market"].notna()].drop(columns="market")
    log.info("只留上市櫃期間：%d → %d 列，%d 家公司，%s 到 %s", n1, len(p), p.firm.nunique(), p.month.min(), p.month.max())
    return p


# ---------------------------------------------------------------- 股價
def share_events(cfg: dict) -> pd.DataFrame:
    """增減資 → firm, date, mult（股數乘數：股票股利 >1、減資 <1、面額變更＝換股率）。"""
    c = read(cfg["tej"]["capital"])
    c["firm"] = c["firm"].str.strip()
    c = c[c["firm"].str.fullmatch(STOCK)].copy()
    c["date"] = to_date(c["date"])
    for k in ["total_shares", "stock_div", "reserve_div", "reduction", "par_shares", "stock_div_rate", "reserve_div_rate",
              "reduction_rate", "par_ratio"]:
        c[k] = num(c[k])
    c = c.dropna(subset=["date"]).sort_values(["firm", "date"])
    s_prev = c.groupby("firm")["total_shares"].shift(1)
    z = lambda s: s.fillna(0)                                     # noqa: E731
    sd_rate = (z(c["stock_div_rate"]) + z(c["reserve_div_rate"])) / 100
    sd_alt = ((z(c["stock_div"]) + z(c["reserve_div"])) / s_prev).fillna(0)
    sd = sd_rate.where(sd_rate > 0, sd_alt)
    red = (z(c["reduction_rate"]) / 100).where(c["reduction_rate"] > 0, (z(c["reduction"]) / s_prev).fillna(0))
    base = c["total_shares"] - z(c["par_shares"])
    par_alt = (c["total_shares"] / base).where((z(c["par_shares"]) != 0) & (base > 0), 1.0)
    par = c["par_ratio"].where(c["par_ratio"] > 0, par_alt).fillna(1.0)
    c["mult"] = ((1 + sd) * (1 - red.clip(upper=0.95)) * par).replace([np.inf, -np.inf], np.nan).fillna(1.0)
    e = c.loc[(c["mult"] - 1).abs() > 1e-6, ["firm", "date", "mult"]]
    log.info("股數調整事件 %d 筆（股票股利、減資、面額變更）", len(e))
    return e


def import_prices(cfg: dict, hist: pd.DataFrame, info: pd.DataFrame) -> pd.DataFrame:
    tj = cfg["tej"]["prices"]
    files = sorted((path("raw") / "tej").glob(tj["files"]))
    if not files:
        raise SystemExit(f"找不到 data/raw/tej/{tj['files']}")
    parts = []
    for f in files:
        x = read(tj, f)
        x["firm"] = x["firm"].str.strip()
        x = x[x["firm"].str.fullmatch(STOCK) & ~x["name"].fillna("").str.endswith("-DR")]
        for k in ["close", "volume", "value", "shares_out"]:
            x[k] = num(x[k])
        x["date"] = to_date(x["date"])
        parts.append(x.drop(columns="name"))
        log.info("%s：%d 列", f.name, len(x))
    d = pd.concat(parts, ignore_index=True).dropna(subset=["date", "close"])
    d = d[d["close"] > 0].drop_duplicates(["firm", "date"]).sort_values(["firm", "date"]).reset_index(drop=True)
    d["volume"] *= 1000            # 千股 → 股
    d["value"] *= 1000             # 千元 → 元
    d["shares_out"] *= 1000

    # 股數調整：事件對到除權日當天或之後第一個有成交的交易日（減資常停止交易數月，不設上限）。
    # 掛牌前（公開發行階段）、最後交易日之後、或公司不在股價檔的事件不影響股價，直接略過。
    ev = share_events(cfg).sort_values("date")
    traded = d.loc[d["volume"] > 0, ["firm", "date"]].sort_values("date")
    span = traded.groupby("firm")["date"].agg(first="min", last="max")
    ev = ev.join(span, on="firm")
    n_out = ev["first"].isna().sum()
    n_pre = (ev["date"] < ev["first"]).sum()
    n_post = (ev["date"] > ev["last"]).sum()
    ev = ev[(ev["date"] >= ev["first"]) & (ev["date"] <= ev["last"])].drop(columns=["first", "last"])
    ev = pd.merge_asof(ev, traded.assign(tdate=traded["date"]), on="date", by="firm",
                       direction="forward").dropna(subset=["tdate"])
    late = ((ev["tdate"] - ev["date"]).dt.days > 120).sum()
    m = ev.groupby(["firm", "tdate"])["mult"].prod().rename("mult").reset_index().rename(columns={"tdate": "date"})
    d = d.merge(m, on=["firm", "date"], how="left")
    d["mult"] = d["mult"].fillna(1.0)
    d["share_factor"] = d.groupby("firm")["mult"].cumprod()
    log.info("股數調整事件對到交易日 %d 筆（其中 %d 筆停止交易超過 120 天後才恢復）；略過：掛牌前 %d、最後交易日後 %d、"
             "不在股價檔 %d", len(m), late, n_pre, n_post, n_out)

    # 日報酬：只用有成交的日子；跨越停止交易期間的報酬算在恢復交易當天
    t = d[d["volume"] > 0].copy()
    prev = t.groupby("firm")["close"].shift(1)
    t["mult_cum"] = t.groupby("firm")["mult"].cumprod()
    step = t["mult_cum"] / t.groupby("firm")["mult_cum"].shift(1)     # 兩個成交日之間發生的股數調整
    t["r"] = t["close"] * step / prev - 1
    lim = np.where(t["date"] < pd.Timestamp(tj["price_limit_change"]), 0.07, 0.10) + 0.005
    bad = t["r"].abs() > lim
    log.info("日報酬超過漲跌幅限制而設為缺值：%d / %d（%.3f%%）", bad.sum(), t["r"].notna().sum(),
             100 * bad.sum() / max(t["r"].notna().sum(), 1))
    t.loc[bad, "r"] = np.nan
    t["lr"] = np.log1p(t["r"])
    w = cfg["merton"]["vol_window_days"]
    t["sigma_e"] = t.groupby("firm")["lr"].transform(lambda s: s.rolling(w, min_periods=int(0.8 * w)).std()) * np.sqrt(250)
    t["illiq_d"] = t["r"].abs() / t["value"].replace(0, np.nan) * 1e9
    d = d.merge(t[["firm", "date", "sigma_e", "illiq_d"]], on=["firm", "date"], how="left")

    d["month"] = d["date"].dt.strftime("%Y-%m")
    d["px_sf"] = d["close"] * d["share_factor"]                     # 換成一致股數基準的價格
    g = d.groupby(["firm", "month"])
    m = pd.DataFrame({"close": g["close"].last(), "share_factor": g["share_factor"].last(),
                      "px_sf_mean": g["px_sf"].mean(), "px_sf_min": g["px_sf"].min(),
                      "sigma_e": g["sigma_e"].last(), "volume": g["volume"].sum(), "value": g["value"].sum(),
                      "illiq": g["illiq_d"].mean(), "shares_out": g["shares_out"].last()}).reset_index()
    # 月平均價、月最低價換成月底股數基準（月中除權時前後價格可比）
    m["avg_close"] = m["px_sf_mean"] / m["share_factor"]
    m["min_close"] = m["px_sf_min"] / m["share_factor"]
    m = m.drop(columns=["px_sf_mean", "px_sf_min"])

    # 月報酬：TEJ 調整後月收盤價（含現金股利與除權還原）
    a = read(cfg["tej"]["prices_adj"])
    a["firm"] = a["firm"].str.strip()
    a = a[a["firm"].str.fullmatch(STOCK)].assign(month=lambda x: ym(x["month"]), close_adj=lambda x: num(x["close_adj"]))
    a = a.dropna(subset=["close_adj"]).sort_values(["firm", "month"])
    a["t"] = pd.PeriodIndex(a["month"], freq="M").astype("int64")
    gap = a.groupby("firm")["t"].diff()
    a["ret"] = (a["close_adj"] / a.groupby("firm")["close_adj"].shift(1) - 1).where(gap == 1)
    m = m.merge(a[["firm", "month", "ret"]], on=["firm", "month"], how="left")

    m["market"] = monthly_market(m, hist)
    n0 = len(m)
    m = m[m["market"].notna()].reset_index(drop=True)
    log.info("prices_monthly：%d 公司月（排除非上市櫃月份 %d），%d 家；月報酬缺值 %.2f%%", len(m), n0 - len(m),
             m.firm.nunique(), 100 * m["ret"].isna().mean())
    return m


# ---------------------------------------------------------------- 財報、市場
def import_financials(cfg: dict) -> pd.DataFrame:
    tj = cfg["tej"]
    f = read(tj["financials"])
    f["firm"] = f["firm"].str.strip()
    f = f[f["firm"].str.fullmatch(STOCK)].copy()
    for k in ["cash", "total_assets", "current_liab", "noncurrent_liab", "total_liab", "equity", "common_stock", "par"]:
        f[k] = num(f[k])
    f["quarter"] = pd.PeriodIndex(ym(f["ym"]), freq="M").asfreq("Q").astype(str)
    f["shares_out"] = f["common_stock"] * 1000 / f["par"].where(f["par"] > 0, 10.0)   # 股本（千元）／面額 → 股
    n = read(tj["netincome"])
    n["firm"] = n["firm"].str.strip()
    n = n[n["firm"].str.fullmatch(STOCK)].copy()
    n["ni_cum"] = num(n["ni_cum"])
    q = pd.PeriodIndex(ym(n["ym"]), freq="M").asfreq("Q")
    n["quarter"], n["y"], n["qn"] = q.astype(str), q.year, q.quarter
    n = n.drop_duplicates(["firm", "quarter"])
    cum = n.set_index(["firm", "y", "qn"])["ni_cum"]
    prev_fy = cum.reindex(pd.MultiIndex.from_arrays([n["firm"], n["y"] - 1, np.full(len(n), 4)])).to_numpy()
    prev_q = cum.reindex(pd.MultiIndex.from_arrays([n["firm"], n["y"] - 1, n["qn"]])).to_numpy()
    n["net_income_ttm"] = np.where(n["qn"] == 4, n["ni_cum"], n["ni_cum"].to_numpy() + prev_fy - prev_q)
    f = f.merge(n[["firm", "quarter", "net_income_ttm"]], on=["firm", "quarter"], how="left")
    keep = ["firm", "quarter", "current_liab", "noncurrent_liab", "total_liab", "total_assets", "equity",
            "net_income_ttm", "cash", "shares_out"]
    f = f[keep].drop_duplicates(["firm", "quarter"]).sort_values(["firm", "quarter"])
    log.info("financials_quarterly：%d 公司季，%s 到 %s；近四季淨利缺值 %.1f%%", len(f), f.quarter.min(), f.quarter.max(),
             100 * f["net_income_ttm"].isna().mean())
    return f


def import_market(cfg: dict) -> pd.DataFrame:
    mk = read(cfg["tej"]["market"])
    mk = mk.assign(month=ym(mk["month"]), mkt_close=num(mk["mkt_close"])).dropna().sort_values("month")
    rf = read(cfg["tej"]["rf"])
    rf = rf.assign(month=ym(rf["month"]), rf=num(rf["rf"]) / 100)
    mk = mk.merge(rf, on="month", how="left")
    mk["mkt_ret"] = mk["mkt_close"].pct_change()
    log.info("market_monthly：%d 個月，%s 到 %s；無風險利率缺 %d 個月", len(mk), mk.month.min(), mk.month.max(),
             mk.rf.isna().sum())
    return mk[["month", "mkt_close", "mkt_ret", "rf"]]


def main() -> None:
    cfg = load_config()
    inter = path("intermediate")
    info, hist, ev = import_company(cfg)
    info.to_csv(inter / "firm_info.csv", index=False)
    ev.to_csv(inter / "distress_events_tej.csv", index=False)   # TEJ 衍生資料，不寫進 data/manual（不散布）
    log.info("firm_info：%d 家；危機事件 %d 筆，類型：%s（寫到 data/intermediate/distress_events_tej.csv，再由 clean_events.py 合併）",
             len(info), len(ev), ev.event_type.value_counts().to_dict())
    import_market(cfg).to_csv(inter / "market_monthly.csv", index=False)
    import_financials(cfg).to_csv(inter / "financials_quarterly.csv", index=False)
    import_prices(cfg, hist, info).to_csv(inter / "prices_monthly.csv", index=False)
    p = import_pledge(cfg, hist)
    p.to_csv(inter / "pledge_monthly.csv", index=False)
    log.info("TEJ 匯入完成")


if __name__ == "__main__":
    main()
