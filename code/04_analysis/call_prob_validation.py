"""第一部分：追繳機率模型的校準（call_prob.py；預測與實現由 margin_call.py 以同一組批次計算）。

每個公司月 t，對「本月底尚未跌破追繳線的批次」預測下個月：
- 月底跌破（close）：t+1 月底收盤價低於追繳價；
- 月內觸及（touch）：t+1 月內最低收盤價低於追繳價（實務上的追繳以每日收盤判斷）。
兩種參數：事前（只用 t 月底以前的波動度）與條件於 t+1 月實際大盤報酬（beta × 大盤＋個股特有波動，
等於事後驗證壓力測試的引擎）。

公司層級（任何一批跌破＝1）：AUC、Brier、分十組校準、平均預測／實際；對照只用最近一批的距離（不用波動度）。
借款層級：預期與實際新跌破借款的總和比、逐月序列的相關，分股災期間與平常時期。
市場層級指數：每月「預期下個月內觸及追繳線的借款」與「預期 3 個月內觸及的借款」占全部質押借款的比例。
輸出：output/tables/call_prob_summary.csv、call_prob_calibration.csv、call_prob_index.csv
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "03_construct"))
from call_prob import p_touch  # noqa: E402
from estimators import auc, brier  # noqa: E402
from utils import get_logger, path  # noqa: E402

log = get_logger("call_prob_validation")
BGK_BETA = 0.5825971579390107  # Broadie, Glasserman & Kou (1997) 離散監控連續近似常數 −ζ(1/2)/√(2π)
VARIANTS = [("ex_ante", "close1", "事前，月底跌破"), ("ex_ante", "touch1", "事前，月內觸及"),
            ("conditional", "close1", "條件於實際大盤，月底跌破"), ("conditional", "touch1", "條件於實際大盤，月內觸及")]


def crash_months() -> set:
    """預測月份落在股災前一個月或股災當月（實現月份為股災當月或下個月）。"""
    f = path("manual") / "crash_events.csv"
    if not f.exists():
        f = path("tables") / "crash_events_detected.csv"
    if not f.exists():
        return set()
    ev = pd.read_csv(f)
    ev = ev[ev["use"] == 1] if "use" in ev else ev
    out = set()
    for m in ev["month"]:
        e = pd.Period(m, "M")
        out |= {str(e - 1), str(e)}
    return out


def main() -> None:
    p = pd.read_csv(path("final") / "firm_month_panel.csv", dtype={"firm": str})
    if "pmax_close1" not in p:
        log.warning("面板沒有追繳機率欄位（margin_call.py 需要 sigma_e），略過")
        return
    crash = crash_months()
    v = p[(p["pend1"] > 0) & (p["obs1"] == p["pend1"])].copy()
    v["crash"] = v["month"].isin(crash)
    rows, cal = [], []
    for kind, tgt, label in VARIANTS:
        sfx = "_c" if kind == "conditional" else ""
        pc, yc = f"pmax_{tgt}{sfx}", f"ry_{tgt}"
        q = v[v[pc].notna()]
        if kind == "conditional":
            # 使用 obs1_c == pend1 篩選條件版有效觀測值，避免極安全批次因浮點下溢為 0.0 而被 ep_*_c > 0 誤刪
            if "obs1_c" in q.columns and "pend1_c" in q.columns:
                q = q[(q["pend1_c"] == q["pend1"]) & (q["obs1_c"] == q["pend1"])]
            else:
                q = q[q[f"ep_{tgt}_c"] > 0]
        y, s = q[yc].to_numpy(float), q[pc].to_numpy(float)
        base = -q["dmin"].to_numpy(float)
        ep, r = q[f"ep_{tgt}{sfx}"], q[f"r_{tgt}"]
        mth = q.groupby("month").agg(pred=(f"ep_{tgt}{sfx}", "sum"), real=(f"r_{tgt}", "sum"))
        row = {"variant": label, "kind": kind, "target": tgt, "n_firm_months": len(q), "n_firms": q.firm.nunique(),
               "event_rate": y.mean(), "mean_pred": s.mean(), "auc": auc(y, s), "auc_distance_only": auc(y, base),
               "brier": brier(y, s), "brier_climatology": brier(y, np.full_like(y, y.mean())),
               "loan_pred_bn": ep.sum() / 1e9, "loan_real_bn": r.sum() / 1e9,
               "loan_real_over_pred": r.sum() / ep.sum() if ep.sum() > 0 else np.nan,
               "monthly_corr": mth["pred"].corr(mth["real"])}
        for lab, sub in [("crash", q[q.crash]), ("normal", q[~q.crash])]:
            row[f"auc_{lab}"] = auc(sub[yc].to_numpy(float), sub[pc].to_numpy(float)) if len(sub) else np.nan
            row[f"real_over_pred_{lab}"] = sub[f"r_{tgt}"].sum() / sub[f"ep_{tgt}{sfx}"].sum() \
                if sub[f"ep_{tgt}{sfx}"].sum() > 0 else np.nan
        rows.append(row)
        dec = pd.qcut(pd.Series(s).rank(method="first"), 10, labels=False).to_numpy()
        c = pd.DataFrame({"decile": dec + 1, "pred": s, "real": y}).groupby("decile").agg(
            pred=("pred", "mean"), real=("real", "mean"), n=("real", "size")).reset_index()
        c["variant"] = label
        cal.append(c)
    summ = pd.DataFrame(rows)
    summ.to_csv(path("tables") / "call_prob_summary.csv", index=False)
    pd.concat(cal).to_csv(path("tables") / "call_prob_calibration.csv", index=False)
    log.info("追繳機率校準：\n%s", summ[["variant", "n_firm_months", "event_rate", "mean_pred", "auc", "auc_distance_only",
                                      "loan_real_over_pred", "monthly_corr", "real_over_pred_crash",
                                      "real_over_pred_normal"]].round(3).to_string(index=False))

    # BGK（1997）每日收盤離散監控修正對照（假設每月 21 個交易日）：檢驗連續監控假設解釋多少高機率組高估
    if "dmin" in v.columns and "sigma_e" in v.columns:
        vb = v[v["dmin"].notna() & (v["sigma_e"] > 0)].copy()
        s1 = vb["sigma_e"].to_numpy(float) / np.sqrt(12)
        nu1 = -0.5 * s1 ** 2
        dmin = vb["dmin"].to_numpy(float)
        p_cont = p_touch(dmin, nu1, s1)
        p_bgk = p_touch(dmin + BGK_BETA * s1 / np.sqrt(21), nu1, s1)
        y_t = vb["ry_touch1"].to_numpy(float)
        dec = pd.qcut(pd.Series(p_cont).rank(method="first"), 10, labels=False).to_numpy()
        d10 = dec == 9
        bgk_df = pd.DataFrame([
            {"model": "連續監控（原公式）", "n_firm_months": len(vb), "event_rate": y_t.mean(),
             "mean_pred": p_cont.mean(), "auc": auc(y_t, p_cont), "brier": brier(y_t, p_cont),
             "dec10_pred": p_cont[d10].mean(), "dec10_real": y_t[d10].mean()},
            {"model": "BGK 每日離散監控修正（21日）", "n_firm_months": len(vb), "event_rate": y_t.mean(),
             "mean_pred": p_bgk.mean(), "auc": auc(y_t, p_bgk), "brier": brier(y_t, p_bgk),
             "dec10_pred": p_bgk[d10].mean(), "dec10_real": y_t[d10].mean()},
        ])
        bgk_df.to_csv(path("tables") / "call_prob_bgk_check.csv", index=False)
        log.info("BGK 每日離散監控修正對照：\n%s", bgk_df.round(4).to_string(index=False))

    # 市場層級指數（全部有質押的公司月；實現值只算有觀察到下個月的批次）
    g = p.groupby("month")
    idx = pd.DataFrame({"loan_total": g["loan"].sum(), "loan_ok": g["loan_ok"].sum(),
                        "breach_loan": g["loan_if_00"].sum() if "loan_if_00" in p else np.nan,
                        "e_touch1": g["e_touch1"].sum(), "e_touch3": g["e_touch3"].sum(), "e_close1": g["e_close1"].sum(),
                        "real_touch1": g["r_touch1"].sum(), "real_close1": g["r_close1"].sum(),
                        "pred_touch1_obs": g["ep_touch1"].sum(), "pred_close1_obs": g["ep_close1"].sum()}).reset_index()
    for c in ["e_touch1", "e_touch3", "e_close1", "breach_loan"]:
        idx[f"{c}_share"] = idx[c] / idx["loan_total"]
    idx["crash"] = idx["month"].isin(crash).astype(int)
    idx.to_csv(path("tables") / "call_prob_index.csv", index=False)
    top = idx.sort_values("e_touch3_share", ascending=False).head(8)
    log.info("指數（預期 3 個月內觸及追繳線的借款占比）最高的月份：\n%s",
             top[["month", "e_touch3_share", "e_touch1_share", "crash"]].round(3).to_string(index=False))


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    main()
