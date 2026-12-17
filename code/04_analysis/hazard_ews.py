"""RQ5 預警：斷頭價距離能否改善財務危機的樣本外預測（離散時間 hazard，Shumway 2001）。

Pr(危機在 (t, t+12] 月發生 | 存活到 t) = Λ(a + b'Baseline_t + c'Pledge_t)
- Baseline：DD、log 市值、過去 12 個月超額報酬、σ_E、槓桿、ROA、現金／資產（Campbell 等 2008 的變數組）。
- Augmented：再加入董監質押比率、質押／接近斷頭／已跌破股數占流通股數。
- 樣本外：擴張視窗。預測第 Y 年時，只用結果窗口在 Y 年 1 月以前已完全觀察到的公司月估計
  （t ≤ Y-01 − 1 − 12），避免用到未來資訊。
- 指標：AUC、Brier、預測 PD 最高 10% 的事件涵蓋率；AUC 差異以公司重抽自助法檢定；
  另報告樣本內「新增質押變數聯合為 0」的群集穩健 Wald 檢定。事件只有約百家公司時，
  樣本外 AUC 差異的檢定力很低（模擬中 logit 效果 +1～2 也常不顯著），兩者要一起看。
- 三種危機定義：strict（下市、重整、跳票、紓困）、broad（再加全額交割、停止買賣、淨值為負）、pd（Merton PD > 5%）。
輸出：output/tables/hazard_insample.csv、hazard_oos_metrics.csv、hazard_oos_predictions.csv
"""
from __future__ import annotations

import argparse
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from estimators import auc, auc_diff_bootstrap, brier, decile_capture, logit_cluster  # noqa: E402
from utils import get_logger, load_config, month_index, path, winsorize  # noqa: E402

log = get_logger("hazard")


def fit_predict(train: pd.DataFrame, test: pd.DataFrame, y: str, x: list[str]) -> np.ndarray:
    x = [c for c in x if train[c].std() > 0]          # 訓練期間沒有變異的變數（例如早期沒有人跌破）略過
    Xtr = sm.add_constant(train[x].astype(float), has_constant="add")
    Xte = sm.add_constant(test[x].astype(float), has_constant="add")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            m = sm.Logit(train[y].astype(float), Xtr).fit(disp=0, maxiter=200)
        except np.linalg.LinAlgError:
            m = sm.Logit(train[y].astype(float), Xtr).fit(disp=0, maxiter=500, method="bfgs")
    return m.predict(Xte).to_numpy()


def main() -> None:
    cfg = load_config()
    hz = cfg["analysis"]["hazard"]
    H = cfg["distress"]["horizon_months"]
    p = pd.read_csv(path("final") / "firm_month_panel.csv", dtype={"firm": str})
    base, add = hz["baseline"], hz["augmented_add"]
    miss = [c for c in base + add if c not in p or p[c].isna().mean() > 0.5]
    if miss:
        log.warning("下列變數缺值超過一半（例如彙總報表沒有現金），從模型拿掉：%s", miss)
        base, add = [c for c in base if c not in miss], [c for c in add if c not in miss]
    aug = base + add
    for c in set(aug):
        p[c] = p[c].replace([np.inf, -np.inf], np.nan)
    ins, mets, preds = [], [], []
    for lab in ["strict", "broad", "pd"]:
        y = f"distress_{lab}_f{H}"
        d_raw = p[(p[f"alive_{lab}"] == 1)].dropna(subset=aug + [y]).copy()
        n_ev = d_raw.loc[d_raw[y] == 1, "firm"].nunique()
        if n_ev < 20:
            log.warning("%s：事件公司只有 %d 家，略過", lab, n_ev)
            continue
        d_in = d_raw.copy()
        for c in set(aug):
            d_in[c] = winsorize(d_in[c])
        for name, x in [("baseline", base), ("augmented", aug)]:
            r, _ = logit_cluster(d_in, y, x)
            t = pd.DataFrame({"term": r.params.index, "coef": r.params.values, "se": r.bse.values,
                              "p": r.pvalues.values})
            t["model"], t["definition"], t["nobs"], t["pseudo_r2"] = name, lab, int(r.nobs), r.prsquared
            ins.append(t)
        # 樣本內：新增的質押變數聯合為 0 的 Wald 檢定（公司群集）
        added = [c for c in add if c in r.params.index]
        w = r.wald_test(" = 0, ".join(added) + " = 0", scalar=True) if added else None
        wald_p = float(w.pvalue) if w is not None else np.nan
        # 樣本外擴張視窗（嚴格僅以訓練期分位數縮尾，避免樣本外任何前瞻資訊）
        d_raw["year"] = d_raw["month"].str[:4].astype(int)
        years = range(hz["oos_start_year"], d_raw["year"].max() + 1)
        oos = []
        for Y in years:
            cutoff = int(month_index(pd.Series([f"{Y}-01"]))[0]) - 1 - H
            tr, te = d_raw[d_raw.t <= cutoff].copy(), d_raw[d_raw.year == Y].copy()
            if tr[y].sum() < 10 or te.empty:
                continue
            for c in set(aug):
                lo, hi = tr[c].quantile(0.01), tr[c].quantile(0.99)
                tr[c] = tr[c].clip(lo, hi)
                te[c] = te[c].clip(lo, hi)
            oos.append(te[["firm", "month", "year", y]].assign(
                p_base=fit_predict(tr, te, y, base), p_aug=fit_predict(tr, te, y, aug)))
        if not oos:
            continue
        o = pd.concat(oos, ignore_index=True)
        bt = auc_diff_bootstrap(o[y], o.p_base, o.p_aug, o.firm, reps=hz["bootstrap_reps"], seed=cfg["analysis"]["seed"])
        # n_event_months_oos：樣本外「未來 12 個月內發生」為 1 的公司月數（一個事件最多對應 12 個月）
        mets.append({"definition": lab, "n_obs": len(o), "n_event_months_oos": int(o[y].sum()),
                     "n_event_firms_oos": int(o.loc[o[y] == 1, "firm"].nunique()), "n_event_firms_all": n_ev,
                     "insample_wald_p_added": wald_p,
                     "auc_base": auc(o[y], o.p_base), "auc_aug": auc(o[y], o.p_aug),
                     "brier_base": brier(o[y], o.p_base), "brier_aug": brier(o[y], o.p_aug),
                     "top10_capture_base": decile_capture(o[y], o.p_base),
                     "top10_capture_aug": decile_capture(o[y], o.p_aug), **bt})
        preds.append(o.rename(columns={y: "y"}).assign(definition=lab))
    pd.concat(ins).to_csv(path("tables") / "hazard_insample.csv", index=False)
    mt = pd.DataFrame(mets)
    mt.to_csv(path("tables") / "hazard_oos_metrics.csv", index=False)
    if preds:
        pd.concat(preds).to_csv(path("tables") / "hazard_oos_predictions.csv", index=False)
    log.info("樣本外預測力：\n%s", mt.round(4).to_string(index=False))


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    main()
