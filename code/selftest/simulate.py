"""產生模擬的「清理後中間資料」，格式與 02_clean 的輸出完全相同，用來檢查 03–05 步驟。

模擬世界（已知真值）：
- 月市場報酬 N(0.8%, 4%)，另外放入五次股災（2011-08、2015-08、2020-03、2022-06～09、2025-04）。
- 600 家一般公司＋20 家金融業（應被排除），80 個集團各 2–5 家；約 50% 公司董監從不質押、35% 中度、15% 高度質押。
- 每位董監依股價動能增減質押；設質參考價＝當月平均價，成數 0.6、維持率 1.3（與 config 相同）。
- 擔保品跌破追繳線時，60% 機率下個月被強制賣出（30% 還款解除、10% 不處理）：董監持股與設質股數減少，
  並對股價造成 −κ × 賣出股數／流通股數 的額外衝擊（平時 κ＝5，股災後 6 個月流動性差 κ＝12），同集團其他公司下個月報酬每家 −6%（傳染，上限 −15%）。
- 財務危機月機率 logit = −5.0 − 0.45·DD + 30·已跌破股數／流通股數 + 2.5·1[過去 12 個月曾有 >0.1% 股數跌破]；
  發生後兩個月下市。
因此分析程式應該找到：接近或跌破追繳線 → ΔDD 為負；股災時高曝險公司 DD 下降較多；
加入質押變數後 hazard 模型樣本外 AUC 提高；壓力測試的風險借款隨衝擊增加；集團同儕被斷頭 → ΔDD 為負。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import get_logger, load_config, path  # noqa: E402

log = get_logger("simulate")

CRASH = {"2011-08": -0.12, "2011-09": -0.07, "2015-08": -0.13, "2015-09": -0.05, "2020-03": -0.17,
         "2022-06": -0.06, "2022-07": -0.05, "2022-08": -0.05, "2022-09": -0.05, "2025-04": -0.16}
INDUSTRIES = ["半導體業", "電子零組件業", "光電業", "鋼鐵工業", "塑膠工業", "建材營造業", "紡織纖維", "生技醫療業"]


def main(seed: int = 20261128, n_firms: int = 600, n_fin: int = 20) -> None:
    cfg = load_config()
    rng = np.random.default_rng(seed)
    ltv, mm = cfg["pledge_terms"]["ltv"], cfg["pledge_terms"]["maintenance"]
    months = pd.period_range(cfg["sample"]["burn_in_start"], cfg["sample"]["end_month"], freq="M").astype(str).tolist()
    T = len(months)
    mkt = rng.normal(0.008, 0.04, T)
    for k, v in CRASH.items():
        if k in months:
            mkt[months.index(k)] = v
    crash_idx = [months.index(k) for k in CRASH if k in months]
    vol_mult = np.ones(T)
    for c in crash_idx:
        vol_mult[c:c + 6] = 1.5

    N = n_firms + n_fin
    firms = [f"{1000 + i}" for i in range(N)]
    industry = [INDUSTRIES[i % len(INDUSTRIES)] for i in range(n_firms)] + ["金融保險業"] * n_fin
    beta = rng.uniform(0.6, 1.5, N)
    sig = rng.uniform(0.04, 0.09, N)
    shares_out = np.exp(rng.normal(np.log(2e8), 0.8, N)).round(-3)
    P = np.exp(rng.normal(np.log(40), 0.6, N))
    lev = rng.uniform(0.2, 0.65, N)
    E0 = P * shares_out / 1000
    F_tot0 = E0 * lev / (1 - lev)
    roa = rng.normal(0.04, 0.04, N)
    turnover = rng.uniform(0.03, 0.15, N)
    cash_r = rng.uniform(0.03, 0.25, N)
    # 集團：50 個，每個 2–5 家，共用一個法人董監
    group = np.full(N, -1)
    order = rng.permutation(n_firms)
    pos = 0
    n_groups = 80
    for g in range(n_groups):
        k = int(rng.integers(2, 6))
        group[order[pos:pos + k]] = g
        pos += k
    # 董監
    ptype = rng.choice(["none", "mod", "heavy"], N, p=[0.50, 0.35, 0.15])
    holders = []
    for i in range(N):
        k = int(rng.integers(3, 8))
        frac = rng.dirichlet(np.ones(k)) * rng.uniform(0.1, 0.5)
        names = [f"董事{j}" for j in range(k)]
        if group[i] >= 0:
            names[0] = f"集團{group[i]}投資股份有限公司"
        target = {"none": 0.0, "mod": rng.uniform(0.1, 0.4), "heavy": rng.uniform(0.5, 0.9)}[ptype[i]]
        hs = []
        for j in range(k):
            held = frac[j] * shares_out[i]
            tj = target * rng.uniform(0.5, 1.2) if target > 0 else 0.0
            pl = min(held, held * tj * rng.uniform(0.5, 1.0))
            hs.append({"name": names[j], "held": held, "target": min(tj, 0.95),
                       "tr": [[P[i], pl]] if pl > 0 else [], "forced": 0.0})
        holders.append(hs)

    alive = np.ones(N, bool)
    stress_hist = np.zeros(N, int)
    exit_at = np.full(N, 10**9)
    impact_next = np.zeros(N)
    contagion_next = np.zeros(N)
    price_rows, pledge_rows, events, truth_rows = [], [], [], []
    P_prev = P.copy()
    mom = np.zeros(N)
    for t in range(T):
        forced_now = np.zeros(N)
        new_impact = np.zeros(N)
        for i in range(N):
            if not alive[i] or t >= exit_at[i]:
                alive[i] = False
                continue
            s_ann = np.sqrt(12) * np.sqrt((beta[i] * 0.04) ** 2 + sig[i] ** 2) * vol_mult[t]
            r = beta[i] * mkt[t] + sig[i] * vol_mult[t] * rng.normal() - impact_next[i] - contagion_next[i]
            r = max(r, -0.6)
            P_new = P_prev[i] * np.exp(r)
            avg = np.sqrt(P_prev[i] * P_new)
            mom[i] = 0.8 * mom[i] + 0.2 * r
            breach_sh = near_sh = 0.0
            for h in holders[i]:
                # 上月決定的強制賣出在本月執行
                if h["forced"] > 0:
                    f = min(h["forced"], sum(x[1] for x in h["tr"]))
                    hit = [x for x in h["tr"] if P_prev[i] < mm * ltv * x[0]]
                    left = f
                    for x in hit:
                        take = min(left, x[1])
                        x[1] -= take
                        left -= take
                    h["tr"] = [x for x in h["tr"] if x[1] > 1]
                    h["held"] -= f
                    forced_now[i] += f
                    h["forced"] = 0.0
                pl = sum(x[1] for x in h["tr"])
                if h["target"] > 0:
                    u = rng.random()
                    if u < 0.06 + 0.5 * max(mom[i], 0):
                        add = max(0.0, min(h["held"] * h["target"] - pl, h["held"] - pl)) * rng.uniform(0.3, 1.0)
                        if add > 1:
                            h["tr"].append([avg, add])
                    elif u > 0.96:
                        cut = rng.uniform(0.2, 0.5)
                        for x in h["tr"]:
                            x[1] *= 1 - cut
                pl = sum(x[1] for x in h["tr"])
                b = sum(x[1] for x in h["tr"] if P_new < mm * ltv * x[0])
                nr = sum(x[1] for x in h["tr"] if P_new < mm * ltv * x[0] / 0.8)
                breach_sh += b
                near_sh += nr
                if b > 0:
                    u2 = rng.random()
                    if u2 < 0.6:                       # 下個月被強制賣出
                        h["forced"] = b
                    elif u2 < 0.9:                     # 董監還款或補擔保，解除跌破的那幾批
                        h["tr"] = [x for x in h["tr"] if P_new >= mm * ltv * x[0]]
                pledge_rows.append((firms[i], months[t], h["name"], round(h["held"]), round(pl)))
            vol = turnover[i] * shares_out[i] * np.exp(rng.normal(0, 0.3)) + forced_now[i]
            value = vol * avg
            truth_rows.append((firms[i], months[t], breach_sh / shares_out[i], near_sh / shares_out[i],
                               forced_now[i] / shares_out[i], int(stress_hist[i] > 0)))
            price_rows.append((firms[i], months[t], P_new, avg, 1.0, np.exp(r) - 1, s_ann * np.exp(rng.normal(0, 0.05)),
                               vol, value, abs(np.exp(r) - 1) / value * 1e9))
            # 財務危機
            E = P_new * shares_out[i] / 1000
            F = F_tot0[i] * (0.6 + 0.5 * 0.4) * np.exp(0.01 * t / 12)
            sV = E / (E + F) * s_ann + F / (E + F) * (0.05 + 0.25 * s_ann)
            DD = (np.log((E + F) / F) + (0.02 - 0.5 * sV**2)) / sV
            bshare = breach_sh / shares_out[i]
            if industry[i] != "金融保險業" and t >= 12:
                stress_hist[i] = max(stress_hist[i] - 1, 12 if bshare > 0.001 else 0)   # 過去 12 個月曾被追繳
                pr = 1 / (1 + np.exp(-(-5.0 - 0.45 * DD + 30 * bshare + 2.5 * (stress_hist[i] > 0))))
                if rng.random() < pr:
                    typ = rng.choice(["下市_非合併", "聲請重整", "跳票退票", "銀行團紓困_債務協商"])
                    day = int(rng.integers(1, 28))
                    events.append((firms[i], f"{months[t]}-{day:02d}", typ, "模擬"))
                    exit_at[i] = t + 2
                elif rng.random() < pr * 1.5:
                    events.append((firms[i], f"{months[t]}-15", "全額交割", "模擬"))
            new_impact[i] = 0.0
            P_prev[i] = P_new
        # 下個月的價格壓力與集團傳染
        kappa = 12.0 if vol_mult[t] > 1 else 5.0     # 股災期間市場流動性差，賣壓的價格衝擊較大
        impact_next = kappa * forced_now / shares_out
        contagion_next = np.zeros(N)
        for g in range(n_groups):
            mem = np.where(group == g)[0]
            hit = mem[forced_now[mem] > 0]
            for i in mem:
                n_peer = len([j for j in hit if j != i])
                contagion_next[i] = min(0.06 * n_peer, 0.15)

    prices = pd.DataFrame(price_rows, columns=["firm", "month", "close", "avg_close", "share_factor", "ret", "sigma_e",
                                               "volume", "value", "illiq"])
    pledge = pd.DataFrame(pledge_rows, columns=["firm", "month", "holder", "shares_held", "shares_pledged"])
    pledge["role"] = np.where(pledge["holder"].str.contains("公司"), "法人董事", "董事")
    # 財報（季）
    fin_rows = []
    quarters = pd.period_range(months[0], months[-1], freq="Q")
    last_month = prices.groupby("firm")["month"].max()
    for i in range(N):
        for q in quarters:
            qend = (q.end_time.to_period("M")).strftime("%Y-%m")
            if qend > last_month.get(firms[i], "0000"):
                break
            tq = months.index(qend) if qend in months else 0
            Ft = F_tot0[i] * np.exp(0.01 * tq / 12)
            ta = Ft + 0.6 * E0[i]
            fin_rows.append((firms[i], str(q), 0.6 * Ft, 0.4 * Ft, Ft, ta, ta - Ft, roa[i] * ta, cash_r[i] * ta, shares_out[i]))
    fin = pd.DataFrame(fin_rows, columns=["firm", "quarter", "current_liab", "noncurrent_liab", "total_liab",
                                          "total_assets", "equity", "net_income_ttm", "cash", "shares_out"])
    mk = pd.DataFrame({"month": months, "mkt_ret": mkt, "rf": 0.01})
    mk["mkt_close"] = 8000 * np.exp(np.log1p(mk["mkt_ret"]).cumsum())
    info = pd.DataFrame({"firm": firms, "name": [f"模擬{f}公司" for f in firms],
                         "market": rng.choice(["TWSE", "TPEx"], N), "industry": industry})
    ev = pd.DataFrame(events, columns=["firm", "event_date", "event_type", "source"])

    inter, man = path("intermediate"), path("manual")
    pd.DataFrame(truth_rows, columns=["firm", "month", "true_breach_shout", "true_near_shout", "true_forced_shout",
                                      "true_stress"]).to_csv(path("final").parent / "sim_truth.csv", index=False)
    prices.to_csv(inter / "prices_monthly.csv", index=False)
    pledge.to_csv(inter / "pledge_monthly.csv", index=False)
    fin.to_csv(inter / "financials_quarterly.csv", index=False)
    mk.to_csv(inter / "market_monthly.csv", index=False)
    info.to_csv(inter / "firm_info.csv", index=False)
    ev.to_csv(inter / "distress_events.csv", index=False)
    pd.DataFrame({"month": ["2011-08", "2015-08", "2020-03", "2022-06", "2025-04"],
                  "label": ["模擬股災"] * 5, "use": 1, "verified": "模擬"}).to_csv(man / "crash_events.csv", index=False)
    log.info("模擬完成：%d 家公司、%d 公司月、%d 董監月、財務危機事件 %d 件（嚴格 %d）、全額交割 %d 件",
             N, len(prices), len(pledge), len(ev), (ev.event_type != "全額交割").sum(), (ev.event_type == "全額交割").sum())


if __name__ == "__main__":
    main()
