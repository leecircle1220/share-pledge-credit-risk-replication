"""第三部分：以追繳機率模型做擔保品壓力測試（含因果停止時間賤賣回饋）與歷史回測。

輸入：data/final/margin_call_tranches.csv（margin_call.py 存下的逐批明細：基準月與每次股災前一月，
於 cure_months 逾期重設之後存檔）。

模型（call_prob.py）：大盤在 h 個月內報酬 s 時，個股對數報酬 = β·log(1+s) + ε，ε 為個股特有波動
（s_id = √max(σ²h − β²σ_M²h, (0.5σ√h)²)）。第 0 輪每批質押在期間內觸及追繳線的機率
p_k = touch(d_k, ν_0, s_id)（已跌破批次 p_k = 1），風險借款 = Σ L_k·p_k，擔保品缺口採對數常態期末
精確期望賣權缺口 E[(L_k − S_k·P_{t+1})^+]（消除中位數股價代入 max(0,·) 的 Jensen 低估）。
賤賣回饋（因果停止時間路徑模型）：對每家公司以對偶變數（antithetic variates）抽取 M=20,000 條
有漂移布朗運動終點與路徑最低點的精確聯合實現 (X_1, M_1)。唯有在該條路徑上確實觸及追繳價的批次才觸發
處分（比例 liquidation_share）與額外跌幅 x_{i,m} = min(λ × 處分股數／月成交量, 50%)，進而衝擊同公司
其餘較安全的批次，共迭代 fire_sale_rounds 輪（嚴格滿足停止時間因果性，不讓未跌破路徑承受假性賣壓）。
λ 依 impact_lambda_grid 報告；主結果為 impact_lambda。股災時個股波動度會上升，另以 vol_multiplier_grid
放大 σ（例如 1.5 倍）做壓力波動度情境；歷史回測同時報告各倍數下的預測／實際比，作為這個倍數的參考。
對照：確定性版本（沒有個股特有波動，個股對數報酬 = β·ln(1+s)）。

歷史回測：每次股災前一月的逐批明細，條件於事件後 3 個月大盤的最大跌幅，預測哪些批次會觸及追繳線；
實際值為同一批次在事件後 3 個月內的月內最低收盤價是否低於追繳價（不受之後設質變動影響）。
若有 data/manual/pledgee_shares.csv（firm, month, pledgee_type, shares），另把風險借款按質權人類型分攤。
輸出：output/tables/stress_scenarios.csv、stress_baseline_zero.csv、stress_by_industry.csv、stress_backtest.csv
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import ndtr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "03_construct"))
from call_prob import cond, p_touch  # noqa: E402
from estimators import auc  # noqa: E402
from utils import get_logger, index_to_month, load_config, month_index, path  # noqa: E402

log = get_logger("stress")


def _exact_put_shortfall(L: np.ndarray, S: np.ndarray, price: np.ndarray, nu: np.ndarray, sid: np.ndarray) -> np.ndarray:
    """期末股價 P_1 = price * exp(X_1), X_1 ~ N(nu, sid^2) 下的精確對數常態期望缺口 E[(L - S*P_1)^+]。"""
    out = np.zeros_like(L, dtype=float)
    ok = (L > 0) & (S > 0) & (price > 0) & (sid > 0) & np.isfinite(nu) & np.isfinite(sid)
    k_log = np.log(L[ok] / (S[ok] * price[ok]))
    d2 = (k_log - nu[ok]) / sid[ok]
    d1 = d2 - sid[ok]
    out[ok] = np.clip(L[ok] * ndtr(d2) - S[ok] * price[ok] * np.exp(nu[ok] + 0.5 * sid[ok] ** 2) * ndtr(d1), 0.0, None)
    return out


def firm_inputs(tr: pd.DataFrame, panel_month: pd.DataFrame) -> pd.DataFrame:
    """把公司層級的 beta、波動度、成交量、產業併到逐批明細。"""
    f = panel_month[["firm", "beta", "sigma_e", "volume", "industry", "shares_out"]].copy()
    f["beta"] = f["beta"].fillna(f["beta"].median()).clip(0.2, 2.5)
    f["sigma_e"] = f["sigma_e"].fillna(f["sigma_e"].median())
    f["volume"] = f["volume"].where(f["volume"] > 0).fillna(f["volume"].median())
    t = tr.merge(f, on="firm", how="inner")
    t["d"] = np.log(t["p_now"] / t["p_call"])
    t["shares_raw"] = t["shares_adj"] * t["share_factor"]
    return t


def run_model(t: pd.DataFrame, shock: float, sc: dict, smkt: float, lam: float, h: int = 1,
              deterministic: bool = False, vol_mult: float = 1.0, seed: int = 20261128,
              n_paths: int = 20000) -> list[dict]:
    """單一情境、逐輪的預期風險借款。t：逐批明細（含公司層級欄位）。"""
    beta, sig = t["beta"].to_numpy(float), vol_mult * t["sigma_e"].to_numpy(float)
    nu0, sid = cond(sig, beta, shock, smkt, h=h)
    if deterministic:
        nu0 = beta * np.log1p(shock)
    d, L, S = t["d"].to_numpy(float), t["loan"].to_numpy(float), t["shares_raw"].to_numpy(float)
    firm = pd.factorize(t["firm"])[0]
    nf = firm.max() + 1
    counts = np.maximum(np.bincount(firm, minlength=nf), 1)
    vol = np.bincount(firm, weights=t["volume"].to_numpy(float), minlength=nf) / counts
    price = t["p_now"].to_numpy(float) / t["share_factor"].to_numpy(float)
    price_f = np.bincount(firm, weights=price, minlength=nf) / counts
    total = L.sum()
    rounds = int(sc["fire_sale_rounds"])
    kap = float(sc["liquidation_share"])

    if deterministic:
        extra = np.zeros(nf)
        rows = []
        for rnd in range(rounds + 1):
            nu = nu0 + np.log1p(-extra[firm])
            pk = ((d + nu < 0) | (d <= 0)).astype(float)
            p_end = price * np.exp(nu)
            short = pk * np.clip(L - S * p_end, 0.0, None)
            sold = kap * np.bincount(firm, weights=pk * S, minlength=nf)
            pf = pd.Series(pk).groupby(firm).max().reindex(range(nf)).fillna(0).to_numpy()
            rows.append({"method": "deterministic", "lambda": lam, "vol_mult": vol_mult, "shock": shock,
                         "round": rnd, "n_firms_breach": float(pf.sum()), "loans_at_risk_bn": (L * pk).sum() / 1e9,
                         "loans_at_risk_share": (L * pk).sum() / total if total > 0 else np.nan,
                         "collateral_shortfall_bn": short.sum() / 1e9,
                         "forced_sale_value_bn": (sold * price_f).sum() / 1e9,
                         "mean_extra_drop": float(extra.mean())})
            extra = np.clip(lam * sold / vol, 0.0, 0.5)
        return rows

    # 機率模型：第 0 輪採精確解析公式；第 1..R 輪採精確連續時間路徑因果停止時間模擬（固定種子＋對偶變數）
    pk0 = np.where(d <= 0, 1.0, p_touch(d, nu0, sid))
    short0 = _exact_put_shortfall(L, S, price, nu0, sid)
    sold0 = kap * np.bincount(firm, weights=pk0 * S, minlength=nf)
    pf0 = pd.Series(pk0).groupby(firm).max().reindex(range(nf)).fillna(0).to_numpy()
    rows = [{"method": "model", "lambda": lam, "vol_mult": vol_mult, "shock": shock, "round": 0,
             "n_firms_breach": float(pf0.sum()), "loans_at_risk_bn": (L * pk0).sum() / 1e9,
             "loans_at_risk_share": (L * pk0).sum() / total if total > 0 else np.nan,
             "collateral_shortfall_bn": short0.sum() / 1e9,
             "forced_sale_value_bn": (sold0 * price_f).sum() / 1e9, "mean_extra_drop": 0.0}]
    if rounds <= 0:
        return rows

    m_half = max(n_paths // 2, 1000)
    rng = np.random.default_rng(seed)
    n_firms_r = np.zeros(rounds)
    loans_r = np.zeros(rounds)
    short_r = np.zeros(rounds)
    fval_r = np.zeros(rounds)
    extra_r = np.zeros(rounds)
    # 依公司分組索引一次建立（O(N) 加速）
    order_f = np.argsort(firm, kind="mergesort")
    splits = np.flatnonzero(np.diff(firm[order_f])) + 1
    groups = np.split(order_f, splits)
    for idx in groups:
        f_id = int(firm[idx[0]])
        df_k, Lf_k, Sf_k = d[idx], L[idx], S[idx]
        Vf, pf_px = vol[f_id], price_f[f_id]
        nu_f, sid_f = nu0[idx[0]], sid[idx[0]]
        z0 = rng.standard_normal(m_half)
        u0 = rng.uniform(1e-15, 1.0 - 1e-15, m_half)
        Z = np.concatenate([z0, -z0])
        U = np.concatenate([u0, 1.0 - u0])
        X1 = nu_f + sid_f * Z
        # 給定終點 X1，連續時間有漂移布朗運動在 [0, 1] 最低點之精確條件抽樣（布朗橋極值分佈，零離散誤差）
        min_X = 0.5 * (X1 - np.sqrt(X1 ** 2 - 2.0 * (sid_f ** 2) * np.log(U)))
        hit = (df_k[:, None] <= 0) | (min_X[None, :] <= -df_k[:, None])
        sold_p = kap * (Sf_k[:, None] * hit).sum(axis=0)
        for r_i in range(rounds):
            extra_p = np.clip(lam * sold_p / Vf, 0.0, 0.5)
            shift_p = np.log1p(-extra_p)
            hit = (df_k[:, None] <= 0) | ((min_X[None, :] + shift_p[None, :]) <= -df_k[:, None])
            p_end_m = pf_px * np.exp(X1 + shift_p)
            short_k = np.maximum(0.0, Lf_k[:, None] - Sf_k[:, None] * p_end_m[None, :]).mean(axis=1)
            sold_p = kap * (Sf_k[:, None] * hit).sum(axis=0)
            n_firms_r[r_i] += float(hit.any(axis=0).mean())
            loans_r[r_i] += float((Lf_k * hit.mean(axis=1)).sum())
            short_r[r_i] += float(short_k.sum())
            fval_r[r_i] += float(sold_p.mean() * pf_px)
            extra_r[r_i] += float(extra_p.mean())
    for r_i in range(rounds):
        rows.append({"method": "model", "lambda": lam, "vol_mult": vol_mult, "shock": shock, "round": r_i + 1,
                     "n_firms_breach": float(n_firms_r[r_i]), "loans_at_risk_bn": loans_r[r_i] / 1e9,
                     "loans_at_risk_share": loans_r[r_i] / total if total > 0 else np.nan,
                     "collateral_shortfall_bn": short_r[r_i] / 1e9,
                     "forced_sale_value_bn": fval_r[r_i] / 1e9,
                     "mean_extra_drop": float(extra_r[r_i] / nf)})
    return rows


def realized_touch(tr: pd.DataFrame, prices: pd.DataFrame, months: list[str]) -> np.ndarray:
    """逐批：在 months 內的月內最低價（分割調整）是否低於追繳價。"""
    px = prices[prices["month"].isin(months)].copy()
    lo = px["min_close"] if "min_close" in px else px["close"]
    px["p_lo"] = np.fmin(lo, px["close"]) * px["share_factor"]
    m = px.groupby("firm")["p_lo"].min()
    return (tr["firm"].map(m).to_numpy(float) < tr["p_call"].to_numpy(float)).astype(float)


def main() -> None:
    cfg = load_config()
    sc = cfg["analysis"]["stress"]
    lam0 = sc["impact_lambda"]
    lams = sorted(set(sc.get("impact_lambda_grid", [lam0]) + [lam0]))
    p = pd.read_csv(path("final") / "firm_month_panel.csv", dtype={"firm": str})
    tf = path("final") / "margin_call_tranches.csv"
    if not tf.exists():
        log.warning("沒有逐批明細 %s（margin_call.py 需要 sigma_e），略過壓力測試", tf.name)
        return
    tr_all = pd.read_csv(tf, dtype={"firm": str})
    mkt = pd.read_csv(path("intermediate") / "market_monthly.csv").sort_values("month")
    smkt = float(mkt["mkt_ret"].std())
    as_of = p["month"].max() if sc["as_of"] == "latest" else sc["as_of"]
    base = p[p.month == as_of]
    t = firm_inputs(tr_all[tr_all.month == as_of], base)
    log.info("壓力測試基準月 %s：有質押公司 %d 家、%d 批，推估質押借款 %.1f 億元（大盤月報酬標準差 %.3f）",
             as_of, t.firm.nunique(), len(t), t.loan.sum() / 1e8, smkt)
    rows = []
    vms = sorted(set(sc.get("vol_multiplier_grid", [1.0]) + [1.0]))
    seed = int(cfg["analysis"]["seed"])
    # 另存大盤跌幅 0% 的常態基準對照（檢驗因果賤賣模型在無衝擊下不會虛增跌破公司數）
    z_rows = run_model(t, 0.0, sc, smkt, lam0, seed=seed) + run_model(t, 0.0, sc, smkt, lam0, deterministic=True)
    pd.DataFrame(z_rows).assign(as_of=as_of).to_csv(path("tables") / "stress_baseline_zero.csv", index=False)
    for s in sc["market_shocks"]:
        for lam in lams:
            rows += run_model(t, s, sc, smkt, lam, seed=seed)
        for vm in vms[1:]:
            rows += run_model(t, s, sc, smkt, lam0, vol_mult=vm, seed=seed)
        rows += run_model(t, s, sc, smkt, lam0, deterministic=True)
    out = pd.DataFrame(rows)
    out["as_of"] = as_of
    out.to_csv(path("tables") / "stress_scenarios.csv", index=False)
    show = out[(out["lambda"] == lam0) & (out["vol_mult"] == 1.0)]
    log.info("情境結果（λ=%.2f）：\n%s", lam0, show[["method", "shock", "round", "n_firms_breach", "loans_at_risk_bn",
                                                 "loans_at_risk_share", "collateral_shortfall_bn"]].round(3).to_string(index=False))

    # 產業別（−20% 情境、第 0 輪，模型版）
    s = -0.20
    nu, sid = cond(t["sigma_e"].to_numpy(float), t["beta"].to_numpy(float), s, smkt)
    t["pk"] = np.where(t["d"] <= 0, 1.0, p_touch(t["d"].to_numpy(float), nu, sid))
    t["loans_at_risk"] = t["loan"] * t["pk"]
    ind = t.groupby("industry").agg(n_firms=("firm", "nunique"), loans=("loan", "sum"),
                                    loans_at_risk=("loans_at_risk", "sum")).reset_index()
    ind["share_at_risk"] = ind.loans_at_risk / ind.loans
    ind.sort_values("loans_at_risk", ascending=False).to_csv(path("tables") / "stress_by_industry.csv", index=False)

    pf = path("manual") / "pledgee_shares.csv"
    if pf.exists():
        pg = pd.read_csv(pf, dtype={"firm": str})
        pg = pg[pg.month == as_of]
        w = pg.pivot_table(index="firm", columns="pledgee_type", values="shares", aggfunc="sum").fillna(0)
        w = w.div(w.sum(axis=1), axis=0)
        alloc = w.mul(t.groupby("firm")["loans_at_risk"].sum(), axis=0).sum() / 1e9
        alloc.rename("loans_at_risk_bn").to_csv(path("tables") / "stress_by_pledgee.csv")
        log.info("依質權人類型（−20%%）：\n%s", alloc.round(3).to_string())

    # 歷史回測：同一批次，條件於事件後 3 個月大盤最大跌幅
    man = path("manual") / "crash_events.csv"
    ev = pd.read_csv(man if man.exists() else path("tables") / "crash_events_detected.csv")
    ev = ev[ev["use"] == 1]
    prices = pd.read_csv(path("intermediate") / "prices_monthly.csv", dtype={"firm": str})
    mkt["t"] = month_index(mkt["month"])
    if "mkt_close" not in mkt:
        mkt["mkt_close"] = np.exp(np.log1p(mkt["mkt_ret"]).cumsum())
    bt = []
    for E in month_index(ev["month"]):
        E = int(E)
        pre = index_to_month(E - 1)
        tr = tr_all[tr_all.month == pre]
        if tr.empty:
            continue
        b = firm_inputs(tr, p[p.month == pre])
        c0 = mkt.loc[mkt.t == E - 1, "mkt_close"].iloc[0]
        drop_m = 1 - mkt.loc[(mkt.t >= E) & (mkt.t <= E + 2), "mkt_close"].min() / c0
        nu, sid = cond(b["sigma_e"].to_numpy(float), b["beta"].to_numpy(float), -drop_m, smkt, h=3)
        b["p_model"] = np.where(b["d"] <= 0, 1.0, p_touch(b["d"].to_numpy(float), nu, sid))
        b["p_det"] = ((b["d"] + b["beta"] * np.log1p(-drop_m) < 0) | (b["d"] <= 0)).astype(float)
        b["real"] = realized_touch(b, prices, [index_to_month(E + k) for k in range(3)])
        for vm in vms[1:]:
            nu_v, sid_v = cond(vm * b["sigma_e"].to_numpy(float), b["beta"].to_numpy(float), -drop_m, smkt, h=3)
            b[f"p_vol{vm:g}"] = np.where(b["d"] <= 0, 1.0, p_touch(b["d"].to_numpy(float), nu_v, sid_v))
        fresh = b[b["d"] > 0]                            # 事前尚未跌破的批次
        fm = fresh.groupby("firm").agg(p_model=("p_model", "max"), p_det=("p_det", "max"), real=("real", "max"),
                                       dmin=("d", "min"))
        bt.append({"event": index_to_month(E), "market_drop": drop_m, "n_pledging_firms": b.firm.nunique(),
                   "n_new_breach": int(fm.real.sum()), "auc_pred_vs_new_breach": auc(fm.real.to_numpy(), fm.p_model.to_numpy()),
                   "auc_deterministic": auc(fm.real.to_numpy(), fm.p_det.to_numpy()),
                   "auc_distance_only": auc(fm.real.to_numpy(), -fm.dmin.to_numpy()),
                   "pred_loans_bn": (fresh.loan * fresh.p_model).sum() / 1e9,
                   "pred_loans_det_bn": (fresh.loan * fresh.p_det).sum() / 1e9,
                   "real_loans_bn": (fresh.loan * fresh.real).sum() / 1e9,
                   "pred_firms": fm.p_model.sum(), "real_firms": fm.real.sum(),
                   **{f"pred_loans_vol{vm:g}_bn": (fresh.loan * fresh[f"p_vol{vm:g}"]).sum() / 1e9 for vm in vms[1:]}})
    bt = pd.DataFrame(bt)
    bt.to_csv(path("tables") / "stress_backtest.csv", index=False)
    log.info("歷史回測：\n%s", bt.round(3).to_string(index=False))


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    main()
