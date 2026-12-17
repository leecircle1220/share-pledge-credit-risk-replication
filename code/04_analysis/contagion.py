"""RQ4 系統層：同集團（或同產業）公司被斷頭，是否拖累其他成員的違約距離。

ΔDD_{i,t→t+3} = β·PeerBreach_{−i,g,t} + θ·PeerBreach_{−i,g,t}×Pledge_{i,t} + ρ·PeerBreach_{−i,g,t+6}
               + γ'X_{i,t} + α_i + δ_{ind×t} + ε，群集＝集團
- PeerBreach：同集團其他公司本月「新跌破追繳線」的比例（排除自己）；
- 產業×月固定效果吸收產業共同衝擊，β 識別「同產業、同月份，但集團內有人被斷頭」的差異；
- ρ（6 個月後、結果窗口之外才發生的同儕斷頭）是安慰劑：若只是集團共同衝擊或反射問題，
  未來的同儕斷頭也會「預測」今天的 ΔDD。
輸出：output/tables/contagion.csv
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from estimators import feols, tidy  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "03_construct"))
from build_firm_month import lead  # noqa: E402
from utils import get_logger, load_config, path, standardize  # noqa: E402

log = get_logger("contagion")


def peer_share(p: pd.DataFrame, gcol: str, var: str) -> pd.Series:
    g = p.groupby([gcol, "t"])[var]
    tot, n = g.transform("sum"), g.transform("size")
    return ((tot - p[var]) / (n - 1)).where(n > 1)


def main() -> None:
    cfg = load_config()
    cc = cfg["analysis"]["contagion"]
    p = pd.read_csv(path("final") / "firm_month_panel.csv", dtype={"firm": str})
    p["ind_month"] = p["industry"].astype(str) + "_" + p["month"]
    p["pledge_shout_z"] = standardize(p["pledge_shout"])
    ctrl = cfg["analysis"]["controls"]
    res = []
    for level in ["group", "industry"]:
        gcol = "group_id" if level == "group" else "industry"
        q = p[p[gcol].notna()].copy()
        if level == "group":
            q = q[q["group_size"] >= 2]
        q["peer_breach"] = peer_share(q, gcol, "new_breach")
        q["peer_breach_lead"] = lead(q, "peer_breach", cc["placebo_lead"])
        q["peer_x_pledge"] = q["peer_breach"] * q["pledge_shout_z"]
        fe = ["firm", "ind_month"] if level == "group" else ["firm", "month"]
        x = ["peer_breach", "peer_x_pledge", "peer_breach_lead", "new_breach", "pledge_shout_z"] + ctrl
        r = feols(q, cc["outcome"], x, fe=fe, cluster=gcol)
        t = tidy(r, f"contagion_{level}")
        t["peer_level"] = level
        res.append(t)
    out = pd.concat(res, ignore_index=True)
    out.to_csv(path("tables") / "contagion.csv", index=False)
    log.info("傳染效果：\n%s", out[out.term.str.startswith("peer")][["peer_level", "term", "coef", "se", "p", "nobs",
                                                                    "n_clusters"]].round(4).to_string(index=False))


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    main()
