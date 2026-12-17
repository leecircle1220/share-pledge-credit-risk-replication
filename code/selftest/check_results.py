"""檢查模擬資料上的結果是否符合已知的資料生成機制（見 simulate.py 開頭）。任何一項不符即以錯誤結束。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import path, selftest_mode  # noqa: E402

assert selftest_mode(), "只能在 E_SELFTEST=1 下執行"
T = path("tables")
checks = []


def check(name: str, ok: bool, detail: str) -> None:
    checks.append((name, bool(ok), detail))


p = pd.read_csv(path("final") / "firm_month_panel.csv", dtype={"firm": str}, usecols=["firm", "industry"])
check("金融業已排除", (p.industry == "金融保險業").sum() == 0, "industry 不含 金融保險業")

pf = pd.read_csv(T / "panel_fe.csv")
r = pf[(pf.model == "M2_near_breach") & (pf.term == "breach_shout_z") & (pf.h == 3)].iloc[0]
check("RQ1 已跌破 → 未來 3 個月 ΔDD 為負", r.coef < 0 and r.p < 0.05, f"coef={r.coef:.4f}, p={r.p:.4f}")
b = pf[(pf.model == "M3_dmc_bins") & (pf.h == 3)].set_index("term")
check("RQ1 分組：已跌破的係數低於 25% 以上組", b.loc["bin_breached", "coef"] < b.loc["bin_d25p", "coef"],
      f"breached={b.loc['bin_breached', 'coef']:.4f}, d25p={b.loc['bin_d25p', 'coef']:.4f}")

m6 = pf[(pf.model == "M6_call_prob") & (pf.term == "ecall3_shout_z") & (pf.h == 3)]
if len(m6):
    m6 = m6.iloc[0]
    check("第二部分 追繳機率 → 未來 3 個月 ΔDD 為負", m6.coef < 0 and m6.p < 0.05, f"coef={m6.coef:.4f}, p={m6.p:.4f}")
cpf = T / "call_prob_summary.csv"
if cpf.exists():
    cp = pd.read_csv(cpf).set_index("variant")
    a1 = cp.loc["事前，月底跌破"]
    check("第一部分 追繳機率能區分下個月跌破（AUC > 0.8）", a1.auc > 0.8, f"AUC={a1.auc:.3f}")
    check("第一部分 預期與實際跌破借款同一量級（比值 0.33–3）", 1 / 3 < a1.loan_real_over_pred < 3,
          f"實際／預期={a1.loan_real_over_pred:.2f}")

po = pd.read_csv(T / "event_study_pooled.csv")
q = po[(po.outcome == "dd") & (po.exposure == "near_call_shout") & (po.design == "ddd")].iloc[0]
check("RQ2 股災（相對平常時期）使接近斷頭公司 DD 多下降", q.coef < 0 and q.p < 0.05, f"coef={q.coef:.4f}, p={q.p:.4f}")
check("RQ2 三重差分事前趨勢不顯著（1% 水準）", q.pretrend_p > 0.01, f"pretrend_p={q.pretrend_p:.3f}")
q2 = po[(po.outcome == "dd") & (po.exposure == "pred_breach_shout") & (po.design == "ddd")]
if len(q2):
    q2 = q2.iloc[0]
    check("RQ2 預測跌破曝險同方向", q2.coef < 0, f"coef={q2.coef:.4f}, p={q2.p:.4f}")

det = pd.read_csv(T / "crash_events_detected.csv")
true_m = pd.PeriodIndex(["2011-08", "2015-08", "2020-03", "2022-06", "2025-04"], freq="M")
dm = pd.PeriodIndex(det["month"], freq="M")
found = sum(any(abs((d - t).n) <= 2 for d in dm) for t in true_m)
check("股災自動偵測找到真實股災（±2 個月）", found >= 4, f"找到 {found}/5；偵測結果 {list(det['month'])}")

st = pd.read_csv(T / "stress_scenarios.csv")
if "method" in st:
    st = st[(st["method"] == "model") & (st["lambda"] == st["lambda"].median()) & (st.get("vol_mult", 1.0) == 1.0)]
r0 = st[st["round"] == 0].sort_values("shock", ascending=False)
check("RQ3 風險借款隨跌幅單調增加", np.all(np.diff(r0.loans_at_risk_bn.to_numpy()) >= -1e-9),
      ", ".join(f"{s:.0%}:{v:.2f}" for s, v in zip(r0.shock, r0.loans_at_risk_bn)))
last = st["round"].max()
s20 = st[st.shock == -0.2].set_index("round")
check("RQ3 擔保品螺旋使風險借款增加", s20.loc[last, "loans_at_risk_bn"] >= s20.loc[0, "loans_at_risk_bn"],
      f"第0輪 {s20.loc[0, 'loans_at_risk_bn']:.2f} → 第{last}輪 {s20.loc[last, 'loans_at_risk_bn']:.2f}")
bt = pd.read_csv(T / "stress_backtest.csv")
check("RQ3 回測：預測跌破能區分實際新跌破（平均 AUC > 0.6）", bt.auc_pred_vs_new_breach.mean() > 0.6,
      f"平均 AUC={bt.auc_pred_vs_new_breach.mean():.3f}")

ct = pd.read_csv(T / "contagion.csv")
g = ct[(ct.peer_level == "group") & (ct.term == "peer_breach")].iloc[0]
gl = ct[(ct.peer_level == "group") & (ct.term == "peer_breach_lead")].iloc[0]
check("RQ4 集團同儕被斷頭 → ΔDD 為負", g.coef < 0 and g.p < 0.05, f"coef={g.coef:.4f}, p={g.p:.4f}")
check("RQ4 安慰劑（6 個月後的同儕斷頭）較弱", abs(gl.t) < abs(g.t), f"t_lead={gl.t:.2f}, t={g.t:.2f}")

hm = pd.read_csv(T / "hazard_oos_metrics.csv").set_index("definition")
h = hm.loc["strict"]
check("RQ5 樣本內：質押變數聯合顯著", h.insample_wald_p_added < 0.01, f"Wald p={h.insample_wald_p_added:.4g}")
check("RQ5 加入質押變數後樣本外 AUC 提高", h.auc_aug > h.auc_base,
      f"AUC {h.auc_base:.3f} → {h.auc_aug:.3f}，差異 95% CI [{h.lo:.3f}, {h.hi:.3f}]")

w = max(len(n) for n, _, _ in checks)
for n, ok, d in checks:
    print(f"{'通過' if ok else '未通過'}  {n:<{w}}  {d}")
bad = [n for n, ok, _ in checks if not ok]
if bad:
    sys.exit(f"{len(bad)} 項未通過：{bad}")
print(f"自我測試全部 {len(checks)} 項通過")
