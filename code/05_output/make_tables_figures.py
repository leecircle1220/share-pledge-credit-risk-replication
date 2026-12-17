"""產生研究計畫用的圖與摘要表。

圖 1  fig1_pledge_aggregate.png      ：有質押公司比例、接近斷頭與已跌破的公司比例（月）
圖 2  fig2_dmc_bins.png              ：斷頭價距離分組對未來 3／6 個月 ΔDD 的係數（RQ1）
圖 3  fig3_event_study_dd.png        ：股災事件研究，DD 對「接近斷頭」曝險的動態係數，三重差分與只看股災（RQ2）
圖 4  fig4_stress.png                ：大盤跌 10–40% 時的風險借款，第 0 輪與加上擔保品螺旋（RQ3）
圖 5  fig5_roc.png                   ：樣本外 ROC，基準模型與加入質押變數（RQ5）
圖 6  fig6_call_prob_index.png       ：追繳機率指數：預期 1／3 個月內觸及追繳線的借款占質押借款比例（第三部分）
表    summary.md                     ：各分析的關鍵數字
表    descriptive.csv                ：公司月樣本敘述統計（全樣本、有質押公司月）
表    pledge_by_year.csv             ：各年質押概況（年底月份）
表    pledge_monthly_share.csv       ：各月有質押、接近斷頭、已跌破的公司比例（圖 1 的資料）
自我測試模式下，圖檔名前加 SIMULATED_，避免與真實結果混淆。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import get_logger, path, selftest_mode  # noqa: E402

log = get_logger("figures")
for fam in ["Noto Sans CJK TC", "Noto Sans CJK JP", "PingFang TC", "Heiti TC", "Microsoft JhengHei", "Arial Unicode MS"]:
    if any(fam in f.name for f in matplotlib.font_manager.fontManager.ttflist):
        plt.rcParams["font.family"] = fam
        break
plt.rcParams["axes.unicode_minus"] = False
INK, MUTED, A, B = "#1f2933", "#7b8794", "#2f6db3", "#c8553d"


def fname(n: str) -> Path:
    return path("figures") / (("SIMULATED_" if selftest_mode() else "") + n)


def style(ax, title, xlabel="", ylabel=""):
    ax.set_title(title + ("（模擬資料）" if selftest_mode() else ""), loc="left", fontsize=11, color=INK)
    ax.set_xlabel(xlabel, color=MUTED)
    ax.set_ylabel(ylabel, color=MUTED)
    for s in ["top", "right"]:
        ax.spines[s].set_visible(False)
    ax.grid(axis="y", color="#e4e7eb", lw=0.8)
    ax.tick_params(colors=MUTED)


DESC = [("dd", "違約距離 DD"), ("pd_merton", "Merton 違約機率"), ("log_mcap", "log 市值（千元）"),
        ("leverage", "準市場槓桿 F/(E+F)"), ("roa", "ROA"), ("sigma_e", "股價年化波動度"), ("beta", "beta"),
        ("ret_12m", "過去 12 個月報酬"), ("insider_shout", "董監持股／流通股數"), ("pledge_ratio", "董監設質比率"),
        ("pledge_shout", "設質股數／流通股數"), ("near_call_shout", "接近追繳線股數／流通股數"),
        ("breach_shout", "已跌破股數／流通股數"), ("dmc_wavg", "斷頭價距離（加權）"),
        ("ecall3_shout", "預期 3 個月內跌破股數／流通股數"), ("pfirm3", "公司層級 3 個月追繳機率"),
        ("distress_strict_f12", "未來 12 個月財務危機（嚴格）"), ("distress_broad_f12", "未來 12 個月財務危機（寬鬆）")]


def descriptive_tables(T: Path) -> None:
    """敘述統計與各年質押概況（研究報告表 1、表 2）。"""
    cols = ["firm", "month", "loan", "shares_pledged"] + [c for c, _ in DESC]
    p = pd.read_csv(path("final") / "firm_month_panel.csv", dtype={"firm": str},
                    usecols=lambda c: c in cols)
    rows = []
    for sample, s in [("全樣本", p), ("有質押公司月", p[p["pledge_shout"] > 0])]:
        for c, lab in DESC:
            if c not in s:
                continue
            v = s[c].replace([np.inf, -np.inf], np.nan).dropna()
            rows.append({"sample": sample, "var": c, "label": lab, "n": len(v), "mean": v.mean(), "sd": v.std(),
                         "p10": v.quantile(0.1), "p50": v.median(), "p90": v.quantile(0.9)})
    pd.DataFrame(rows).to_csv(T / "descriptive.csv", index=False)
    p["year"] = p["month"].str[:4]
    last = p[p["month"].str[5:] == "12"]
    g = last.groupby("year")
    yr = pd.DataFrame({"n_firms": g["firm"].nunique(),
                       "share_pledging": g["pledge_shout"].apply(lambda s: (s > 0).mean()),
                       "pledge_shout_mean_pledgers": g.apply(lambda d: d.loc[d.pledge_shout > 0, "pledge_shout"].mean(),
                                                            include_groups=False),
                       "share_near_call": g["near_call_shout"].apply(lambda s: (s > 0).mean()),
                       "share_breached": g["breach_shout"].apply(lambda s: (s > 0).mean()),
                       "loan_bn": g["loan"].sum() / 1e8})
    yr.to_csv(T / "pledge_by_year.csv")


def main() -> None:
    T = path("tables")
    lines = ["# 結果摘要" + ("（模擬資料，非真實結果）" if selftest_mode() else ""), ""]
    p = pd.read_csv(path("final") / "firm_month_panel.csv", dtype={"firm": str},
                    usecols=["firm", "month", "pledge_shout", "near_call_shout", "breach_shout"])
    agg = p.groupby("month").agg(pledge=("pledge_shout", lambda s: (s > 0).mean()),
                                 near=("near_call_shout", lambda s: (s > 0).mean()),
                                 breach=("breach_shout", lambda s: (s > 0).mean()))
    agg.to_csv(T / "pledge_monthly_share.csv")
    descriptive_tables(T)
    x = pd.PeriodIndex(agg.index, freq="M").to_timestamp()
    fig, ax = plt.subplots(figsize=(8, 3.6))
    ax.plot(x, 100 * agg.pledge, color=INK, lw=1.4, label="董監有質押")
    ax.plot(x, 100 * agg.near, color=A, lw=1.4, label="距追繳線 20% 內")
    ax.plot(x, 100 * agg.breach, color=B, lw=1.4, label="已跌破追繳線")
    style(ax, "圖 1　質押與斷頭價距離（占公司數 %）")
    ax.legend(frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(fname("fig1_pledge_aggregate.png"), dpi=160)
    plt.close(fig)

    b = pd.read_csv(T / "panel_fe_dmc_bins.csv")
    order = ["bin_breached", "bin_d00_10", "bin_d10_25", "bin_d25p"]
    lab = ["已跌破", "0–10%", "10–25%", "25% 以上"]
    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    for j, (h, col) in enumerate([(3, A), (6, B)]):
        q = b[b.h == h].set_index("term").reindex(order)
        xs = np.arange(len(order)) + (j - 0.5) * 0.25
        ax.errorbar(xs, q.coef, yerr=1.96 * q.se, fmt="o", color=col, capsize=3, label=f"未來 {h} 個月 ΔDD")
    ax.axhline(0, color=MUTED, lw=0.8)
    ax.set_xticks(range(len(order)), lab)
    style(ax, "圖 2　斷頭價距離分組的係數（基準＝無質押）", "質押股數加權的斷頭價距離", "ΔDD")
    ax.legend(frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(fname("fig2_dmc_bins.png"), dpi=160)
    plt.close(fig)

    es = pd.read_csv(T / "event_study_path.csv")
    q = es[(es.outcome == "dd") & (es.exposure == "near_call_shout")]
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    for des, col, nm in [("ddd", B, "股災相對平常時期（三重差分）"), ("crash_only", MUTED, "只看股災")]:
        r = q[q["design"] == des].sort_values("rel")
        if r.empty:
            continue
        ax.plot(r.rel, r.coef, "o-", color=col, ms=3.5, lw=1.2, label=nm)
        ax.fill_between(r.rel, r.lo, r.hi, color=col, alpha=0.15, lw=0)
    ax.axhline(0, color=MUTED, lw=0.8)
    ax.axvline(-0.5, color=MUTED, lw=0.8, ls=":")
    style(ax, "圖 3　股災前後 DD：接近斷頭曝險 +1 SD 的效果", "相對股災月份", "DD")
    ax.legend(frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(fname("fig3_event_study_dd.png"), dpi=160)
    plt.close(fig)

    st_all = pd.read_csv(T / "stress_scenarios.csv")
    st = st_all
    if "method" in st_all:          # 追繳機率模型版、主結果的 λ
        lam0 = st_all.loc[st_all.method == "model", "lambda"].median()
        st = st_all[(st_all.method == "model") & (st_all["lambda"] == lam0) & (st_all.get("vol_mult", 1.0) == 1.0)]
    last = st["round"].max()
    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    shocks = sorted(st.shock.unique(), reverse=True)
    xs = np.arange(len(shocks))
    r0 = st[st["round"] == 0].set_index("shock").reindex(shocks)
    rl = st[st["round"] == last].set_index("shock").reindex(shocks)
    ax.bar(xs - 0.18, r0.loans_at_risk_bn, 0.36, color=A, label="第 0 輪（只有大盤下跌）")
    ax.bar(xs + 0.18, rl.loans_at_risk_bn, 0.36, color=B, label=f"加上擔保品螺旋（{last} 輪）")
    ax.set_xticks(xs, [f"{int(-100 * s)}%" for s in shocks])
    style(ax, "圖 4　觸及追繳線的質押借款（十億元）", "大盤跌幅", "")
    ax.legend(frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(fname("fig4_stress.png"), dpi=160)
    plt.close(fig)

    ix = T / "call_prob_index.csv"
    if ix.exists():
        idx = pd.read_csv(ix)
        xi = pd.PeriodIndex(idx["month"], freq="M").to_timestamp()
        fig, ax = plt.subplots(figsize=(8, 3.6))
        ax.plot(xi, 100 * idx.e_touch3_share, color=B, lw=1.3, label="預期 3 個月內觸及")
        ax.plot(xi, 100 * idx.e_touch1_share, color=A, lw=1.3, label="預期 1 個月內觸及")
        for m in idx.loc[idx.crash == 1, "month"]:
            ax.axvline(pd.Period(m, "M").to_timestamp(), color=MUTED, lw=0.6, ls=":")
        style(ax, "圖 6　追繳機率指數（占質押借款 %）")
        ax.legend(frameon=False, fontsize=9)
        fig.tight_layout()
        fig.savefig(fname("fig6_call_prob_index.png"), dpi=160)
        plt.close(fig)

    pf = T / "hazard_oos_predictions.csv"
    if pf.exists():
        pr = pd.read_csv(pf)
        fig, ax = plt.subplots(figsize=(4.6, 4.2))
        d = pr[pr.definition == "strict"] if (pr.definition == "strict").any() else pr
        for col, c, nm in [("p_base", MUTED, "基準"), ("p_aug", B, "加入質押變數")]:
            o = np.argsort(-d[col].to_numpy())
            yv = d["y"].to_numpy()[o]
            tpr = np.cumsum(yv) / yv.sum()
            fpr = np.cumsum(1 - yv) / (1 - yv).sum()
            ax.plot(fpr, tpr, color=c, lw=1.5, label=nm)
        ax.plot([0, 1], [0, 1], color="#cbd2d9", lw=0.8)
        style(ax, "圖 5　樣本外 ROC（嚴格定義）", "偽陽性率", "真陽性率")
        ax.legend(frameon=False, fontsize=9, loc="lower right")
        fig.tight_layout()
        fig.savefig(fname("fig5_roc.png"), dpi=160)
        plt.close(fig)

    # 摘要：主文三部分，其後為附錄（原 RQ1 的兩個變數、RQ2 股災、RQ4 傳染、RQ5 預警）
    pf = pd.read_csv(T / "panel_fe.csv")
    cs = T / "call_prob_summary.csv"
    if cs.exists():
        lines += ["## 第一部分 追繳機率模型的校準（下個月）", "",
                  pd.read_csv(cs).round(4).to_markdown(index=False), ""]
    m6 = pf[pf.model.isin(["M6_call_prob", "M6b_call_prob_dd"]) & (pf.term == "ecall3_shout_z")]
    if len(m6):
        lines += ["## 第二部分 追繳機率與未來 ΔDD（預期 3 個月內跌破股數占流通股數，+1 SD）", "",
                  m6[["model", "h", "coef", "se", "p", "nobs"]].round(4).to_markdown(index=False), ""]
        cb = pf[(pf.model == "M7_call_prob_bins") & pf.term.str.startswith("pb_")]
        lines += ["依公司層級 3 個月內觸及機率分組（基準＝無質押）：", "",
                  cb[["h", "term", "coef", "se", "p"]].round(4).to_markdown(index=False), ""]
    lines += ["## 第三部分 擔保品壓力測試（追繳機率模型）", "",
              st_all[["method", "lambda", "vol_mult", "shock", "round", "n_firms_breach", "loans_at_risk_bn", "loans_at_risk_share",
                      "collateral_shortfall_bn"]].round(3).to_markdown(index=False), ""]
    bt = T / "stress_backtest.csv"
    if bt.exists():
        lines += ["歷史回測：", "", pd.read_csv(bt).round(3).to_markdown(index=False), ""]
    m2 = pf[(pf.model == "M2_near_breach") & pf.term.isin(["near_call_shout_z", "breach_shout_z"])]
    lines += ["## 附錄 A 接近／已跌破追繳線與 ΔDD（原 RQ1，+1 SD 的效果）", "",
              m2[["h", "term", "coef", "se", "p", "nobs"]].round(4).to_markdown(index=False), ""]
    po = pd.read_csv(T / "event_study_pooled.csv")
    lines += ["## 附錄 B 股災事件研究（原 RQ2；合併後期係數；ddd＝股災相對平常時期）", "",
              po[["outcome", "exposure", "design", "coef", "se", "p", "pretrend_p"]].round(4).to_markdown(index=False), ""]
    ct = pd.read_csv(T / "contagion.csv")
    lines += ["## 附錄 C 集團／產業傳染（原 RQ4）", "", ct[ct.term.str.startswith("peer")][["peer_level", "term", "coef", "se", "p"]]
              .round(4).to_markdown(index=False), ""]
    hm = T / "hazard_oos_metrics.csv"
    if hm.exists():
        lines += ["## 附錄 D 財務危機樣本外預測（原 RQ5）", "", pd.read_csv(hm).round(4).to_markdown(index=False), ""]
    (T / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    log.info("圖表完成：%s", path("figures"))


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    main()
