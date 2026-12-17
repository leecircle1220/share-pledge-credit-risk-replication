"""RQ1 企業層：質押與斷頭價距離是否預示違約距離惡化（公司月面板固定效果）。

ΔDD_{i,t→t+h} = β'Pledge_{i,t} + γ'X_{i,t} + α_i + δ_{ind×t} + ε，二維群集（公司、月）。
M1 董監質押比率；M2 質押／接近斷頭／已跌破股數占流通股數；M3 斷頭價距離分組（基準＝無質押）；
M4 接近斷頭 × 未來 3 個月市場報酬（狀態相依：只有市場下跌時追繳才會發生，原本預期係數為正；
   同時控制 DD、槓桿、beta、σ_E 與市場報酬的交乘）。**只作探索性結果**：模擬中即使關掉強制賣出與價格衝擊，
   交乘係數仍顯著為負（約 −0.13），代表「接近斷頭」與 DD 對大盤報酬的敏感度本身相關，線性或十分位控制都無法完全吸收；
   排除事後下市的公司也一樣。狀態相依的證據以 crash_event_study.py 的三重差分為準；
M5 以未來 h 個月的 DD 水準為結果。另以成數 × 維持率格點重估 M2（敏感度）。
M6 追繳機率模型（第二部分）：以「預期 3 個月內跌破追繳線的設質股數占流通股數」（ecall3_shout，含已跌破）
   一個變數取代 M2 的接近／已跌破；M6b 另控制 DD 水準（排除均值回歸）；M7 依公司層級追繳機率分組
   （3 個月內觸及機率 <1%、1–10%、10–50%、≥50%、已跌破；基準＝無質押；同樣控制 DD 水準）。成數 × 維持率格點也重估 M6。
輸出：output/tables/panel_fe.csv、panel_fe_dmc_bins.csv、panel_fe_sensitivity.csv、panel_fe_callprob_bins.csv
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from estimators import feols, tidy  # noqa: E402
from utils import get_logger, load_config, path, standardize, winsorize  # noqa: E402

log = get_logger("panel_fe")


def prepare(p: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    p = p.copy()
    p["ind_month"] = p["industry"].astype(str) + "_" + p["month"]
    for c in ["pledge_ratio", "pledge_shout", "near_call_shout", "breach_shout"]:
        p[f"{c}_z"] = standardize(p[c])
    for b in ["breached", "d00_10", "d10_25", "d25p"]:
        p[f"bin_{b}"] = (p["dmc_bin"] == b).astype(float)
    if "ecall3_shout" in p:
        p["ecall3_shout_z"] = standardize(p["ecall3_shout"])
        pl = p["shares_pledged"] > 0
        pf = p["pfirm3"]
        cuts = {"pb_lt01": pl & (p["breach"] <= 0) & (pf < 0.01), "pb_01_10": pl & (p["breach"] <= 0) & pf.between(0.01, 0.10, "left"),
                "pb_10_50": pl & (p["breach"] <= 0) & pf.between(0.10, 0.50, "left"), "pb_50p": pl & (p["breach"] <= 0) & (pf >= 0.50),
                "pb_breached": pl & (p["breach"] > 0)}
        for k, c in cuts.items():
            p[k] = c.astype(float)
    mk = p[["t", "mkt_ret"]].drop_duplicates("t").sort_values("t").set_index("t")["mkt_ret"]
    cum = np.log1p(mk)
    fwd3 = {t: np.expm1(cum.loc[t + 1:t + 3].sum()) if (t + 3) in cum.index else np.nan for t in cum.index}
    p["mkt_fwd3"] = p["t"].map(fwd3)
    p["near_x_mktfwd3"] = p["near_call_shout_z"] * p["mkt_fwd3"]
    # 不同公司對市場報酬的 DD 敏感度本來就不同（高槓桿、低 DD 的公司 DD 對股價變動反應較小），
    # 必須一併控制，否則交乘項會混入這個機械效果
    for c in ["dd", "leverage", "beta", "sigma_e"]:
        p[f"{c}_x_mktfwd3"] = standardize(p[c]) * p["mkt_fwd3"]
    return p


def main() -> None:
    cfg = load_config()
    p = pd.read_csv(path("final") / "firm_month_panel.csv", dtype={"firm": str})
    p = prepare(p, cfg)
    ctrl = cfg["analysis"]["controls"]
    fe = ["firm", "ind_month"]
    cl = ["firm", "month"]
    out = []
    for h in cfg["analysis"]["horizons"]:
        y = f"d_dd_f{h}"
        specs = {
            "M1_pledge_ratio": ["pledge_ratio_z"],
            "M2_near_breach": ["pledge_shout_z", "near_call_shout_z", "breach_shout_z"],
            "M3_dmc_bins": ["pledge_shout_z", "bin_breached", "bin_d00_10", "bin_d10_25", "bin_d25p"],
            "M4_state_dependent": ["pledge_shout_z", "near_call_shout_z", "breach_shout_z", "near_x_mktfwd3",
                                   "dd_x_mktfwd3", "leverage_x_mktfwd3", "beta_x_mktfwd3", "sigma_e_x_mktfwd3"],
        }
        if "ecall3_shout_z" in p:
            specs["M6_call_prob"] = ["pledge_shout_z", "ecall3_shout_z"]
            specs["M6b_call_prob_dd"] = ["pledge_shout_z", "ecall3_shout_z", "dd"]
            specs["M7_call_prob_bins"] = ["pledge_shout_z", "pb_lt01", "pb_01_10", "pb_10_50", "pb_50p", "pb_breached", "dd"]
        for name, x in specs.items():
            r = feols(p, y, x + ctrl, fe=fe, cluster=cl)
            tb = tidy(r, name)
            tb["outcome"], tb["h"] = y, h
            out.append(tb)
        r = feols(p, f"dd_f{h}", specs["M2_near_breach"] + ["dd"] + ctrl, fe=fe, cluster=cl)
        tb = tidy(r, "M5_level")
        tb["outcome"], tb["h"] = f"dd_f{h}", h
        out.append(tb)
    # 穩健性：對結果、曝險與控制變數進行上下 1% 縮尾後重估 M6b（排除極端 DD 與流動性離群值）
    if "ecall3_shout" in p:
        pw = p.copy()
        wcols = ["dd", "ecall3_shout", "pledge_shout"] + [f"d_dd_f{h}" for h in cfg["analysis"]["horizons"]] + ctrl
        for c in set(wcols):
            if c in pw:
                pw[c] = winsorize(pw[c].replace([np.inf, -np.inf], np.nan))
        pw["ecall3_shout_z"] = standardize(pw["ecall3_shout"])
        pw["pledge_shout_z"] = standardize(pw["pledge_shout"])
        for h in cfg["analysis"]["horizons"]:
            y = f"d_dd_f{h}"
            r = feols(pw, y, ["pledge_shout_z", "ecall3_shout_z", "dd"] + ctrl, fe=fe, cluster=cl)
            tb = tidy(r, "M6b_win1")
            tb["outcome"], tb["h"] = y, h
            out.append(tb)
    res = pd.concat(out, ignore_index=True)
    res.to_csv(path("tables") / "panel_fe.csv", index=False)
    bins = res[(res.model == "M3_dmc_bins") & res.term.str.startswith("bin_")]
    bins.to_csv(path("tables") / "panel_fe_dmc_bins.csv", index=False)
    show = res[(res.model == "M2_near_breach") & res.term.isin(["pledge_shout_z", "near_call_shout_z", "breach_shout_z"])]
    log.info("M2（ΔDD）主要係數：\n%s", show[["h", "term", "coef", "se", "p"]].round(4).to_string(index=False))
    cb = res[(res.model == "M7_call_prob_bins") & res.term.str.startswith("pb_")]
    if len(cb):
        cb.to_csv(path("tables") / "panel_fe_callprob_bins.csv", index=False)
        show = res[res.model.isin(["M6_call_prob", "M6b_call_prob_dd"]) & (res.term == "ecall3_shout_z")]
        log.info("M6 追繳機率（ΔDD）：\n%s", show[["model", "h", "coef", "se", "p"]].round(4).to_string(index=False))
    show = res[(res.model == "M4_state_dependent") & (res.term == "near_x_mktfwd3")]
    log.info("M4 接近斷頭 × 未來市場報酬：\n%s", show[["h", "coef", "se", "p"]].round(4).to_string(index=False))

    # 敏感度：成數 × 維持率
    sf = path("final") / "margin_call_sensitivity.csv"
    if sf.exists():
        sens = pd.read_csv(sf, dtype={"firm": str})
        rows = []
        h = 3
        for (ltv, mm), g in sens.groupby(["ltv", "maintenance"]):
            extra = [c for c in ["es_touch3"] if c in g]
            q = p.drop(columns=["near_call_shout_z", "breach_shout_z", "ecall3_shout_z"], errors="ignore").merge(
                g[["firm", "month", "breach", "near"] + extra].rename(
                    columns={"breach": "b_s", "near": "n_s", "es_touch3": "e_s"}), on=["firm", "month"], how="left")
            q["near_call_shout_z"] = standardize(q["n_s"].fillna(0) / q["shares_out"])
            q["breach_shout_z"] = standardize(q["b_s"].fillna(0) / q["shares_out"])
            r = feols(q, f"d_dd_f{h}", ["pledge_shout_z", "near_call_shout_z", "breach_shout_z"] + ctrl, fe=fe, cluster=cl)
            tb = tidy(r, "M2_sensitivity")
            tb["ltv"], tb["maintenance"], tb["h"] = ltv, mm, h
            rows.append(tb[tb.term.isin(["near_call_shout_z", "breach_shout_z"])])
            if extra:
                q["ecall3_shout_z"] = standardize((q["b_s"].fillna(0) + q["e_s"].fillna(0)) / q["shares_out"])
                r = feols(q, f"d_dd_f{h}", ["pledge_shout_z", "ecall3_shout_z"] + ctrl, fe=fe, cluster=cl)
                tb = tidy(r, "M6_sensitivity")
                tb["ltv"], tb["maintenance"], tb["h"] = ltv, mm, h
                rows.append(tb[tb.term == "ecall3_shout_z"])
        sens_out = pd.concat(rows)
        sens_out.to_csv(path("tables") / "panel_fe_sensitivity.csv", index=False)
        log.info("敏感度（h=3）：\n%s", sens_out[["ltv", "maintenance", "term", "coef", "p"]].round(4).to_string(index=False))


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    main()
