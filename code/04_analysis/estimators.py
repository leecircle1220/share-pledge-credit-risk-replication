"""題目 E 共用估計函式（只依賴 numpy／pandas／scipy／statsmodels，方便審查者逐行檢查）。

1. feols                ：多組固定效果（交替投影法吸收）＋一維或二維群集穩健標準誤（CGM 2011）
2. wald_test            ：聯合檢定（以群集數 − 1 為分母自由度的 F 檢定）
3. stacked_event_study  ：多次股災堆疊的連續曝險事件研究（公司×事件、月×事件固定效果）
   stacked_ddd          ：股災 vs 假事件（平常時期）的三重差分，處理「曝險由過去股價路徑形成」的選擇效果
4. logit_cluster        ：離散時間 hazard（Shumway 2001）logit，公司群集標準誤
5. auc／brier／auc_diff_bootstrap：樣本外預測力與公司重抽自助法差異檢定
6. decile_capture       ：預測 PD 前 10% 的公司月涵蓋了多少比例的事件

執行 `python estimators.py --selftest` 以模擬資料檢查每個估計式能還原已知參數。
"""
from __future__ import annotations

import argparse
import warnings

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats


# ---------------------------------------------------------------- 1. 固定效果 OLS
def demean(M: np.ndarray, codes: list[np.ndarray], tol: float = 1e-9, maxit: int = 1000) -> np.ndarray:
    """以交替投影法扣除多組固定效果（Gaure 2013 的 MAP 演算法）。"""
    M = np.array(M, dtype=float, copy=True)
    if not codes:
        return M - M.mean(axis=0)
    scales = np.abs(M).max(axis=0) + 1e-300
    counts = [np.bincount(c) for c in codes]
    for _ in range(maxit):
        delta = 0.0
        for c, n in zip(codes, counts):
            means = np.empty((n.size, M.shape[1]))
            for j in range(M.shape[1]):
                means[:, j] = np.bincount(c, weights=M[:, j], minlength=n.size) / n
            M -= means[c]
            delta = max(delta, float((np.abs(means).max(axis=0) / scales).max()))
        if len(codes) == 1 or delta < tol:
            break
    return M


def _cluster_meat(X: np.ndarray, u: np.ndarray, g: np.ndarray) -> tuple[np.ndarray, int]:
    G = g.max() + 1
    S = np.zeros((G, X.shape[1]))
    for j in range(X.shape[1]):
        S[:, j] = np.bincount(g, weights=X[:, j] * u, minlength=G)
    return S.T @ S, G


def feols(df: pd.DataFrame, y: str, x: list[str], fe: list[str] | None = None,
          cluster: list[str] | str | None = None) -> dict:
    """y = Xβ + Σ固定效果 + ε。fe 可放交乘欄位名稱（先在 df 建好）。

    標準誤：cluster 為一個欄位 → CR1；兩個欄位 → Cameron–Gelbach–Miller 二維群集
    （V = V_a + V_b − V_ab，負特徵值截為 0）；None → HC1。
    t 檢定自由度：群集數最少者 − 1。
    """
    fe = fe or []
    cl = [cluster] if isinstance(cluster, str) else (cluster or [])
    cols = list(dict.fromkeys([y] + x + fe + cl))
    d = df[cols].replace([np.inf, -np.inf], np.nan).dropna()
    codes = [pd.factorize(d[f])[0] for f in fe]
    Y = d[[y]].to_numpy(float)
    X = d[x].to_numpy(float)
    if fe:
        Z = demean(np.hstack([Y, X]), codes)
        Y, X = Z[:, :1], Z[:, 1:]
        names = list(x)
    else:
        X = np.hstack([np.ones((len(d), 1)), X])
        names = ["const"] + list(x)
    Y = Y.ravel()
    keep = np.abs(X).sum(axis=0) > 1e-10          # 被固定效果完全吸收的變數
    Xk = X[:, keep]
    nk = [n for n, k in zip(names, keep) if k]
    bread = np.linalg.pinv(Xk.T @ Xk)
    b = bread @ Xk.T @ Y
    u = Y - Xk @ b
    N, K = Xk.shape
    if not cl:
        meat = (Xk * u[:, None]).T @ (Xk * u[:, None])
        V = N / (N - K) * bread @ meat @ bread
        dof, G_list = N - K, []
    else:
        gs = [pd.factorize(d[c])[0] for c in cl]
        Vs, G_list = [], []
        for g in gs:
            meat, G = _cluster_meat(Xk, u, g)
            Vs.append(G / (G - 1) * (N - 1) / (N - K) * bread @ meat @ bread)
            G_list.append(G)
        if len(gs) == 1:
            V = Vs[0]
        else:
            inter = pd.factorize(pd.Series(gs[0]).astype(str) + "_" + pd.Series(gs[1]).astype(str))[0]
            meat, G12 = _cluster_meat(Xk, u, inter)
            V12 = G12 / (G12 - 1) * (N - 1) / (N - K) * bread @ meat @ bread
            V = Vs[0] + Vs[1] - V12
            w, Q = np.linalg.eigh((V + V.T) / 2)
            V = Q @ np.diag(np.clip(w, 0, None)) @ Q.T
        dof = min(G_list) - 1
    se = np.sqrt(np.clip(np.diag(V), 0, None))
    tval = np.divide(b, se, out=np.full_like(b, np.nan), where=se > 0)
    pval = 2 * stats.t.sf(np.abs(tval), dof)
    ybar_resid = Y - Y.mean() if not fe else Y
    r2w = 1 - (u @ u) / (ybar_resid @ ybar_resid) if (ybar_resid @ ybar_resid) > 0 else np.nan
    return {"params": pd.Series(b, nk), "se": pd.Series(se, nk), "t": pd.Series(tval, nk),
            "p": pd.Series(pval, nk), "vcov": pd.DataFrame(V, nk, nk), "nobs": N, "dof": dof,
            "n_clusters": G_list, "r2_within": r2w, "dropped": [n for n, k in zip(names, keep) if not k]}


def wald_test(res: dict, names: list[str]) -> dict:
    names = [n for n in names if n in res["params"].index]
    if not names:
        return {"F": np.nan, "p": np.nan, "q": 0}
    b = res["params"][names].to_numpy()
    V = res["vcov"].loc[names, names].to_numpy()
    q = len(names)
    F = float(b @ np.linalg.pinv(V) @ b) / q
    return {"F": F, "p": float(stats.f.sf(F, q, res["dof"])), "q": q}


def tidy(res: dict, label: str = "") -> pd.DataFrame:
    out = pd.DataFrame({"term": res["params"].index, "coef": res["params"].values, "se": res["se"].values,
                        "t": res["t"].values, "p": res["p"].values})
    out["nobs"], out["n_clusters"], out["model"] = res["nobs"], str(res["n_clusters"]), label
    return out


# ---------------------------------------------------------------- 3. 堆疊事件研究
def stacked_event_study(panel: pd.DataFrame, events: list[int], y: str, expo: str, window=(-12, 12), ref=-1,
                        post_controls: list[str] | None = None, unit="firm", time="t",
                        extra_fe: str | None = None, cluster: str = "firm", control_mode: str = "full",
                        stratum: str | None = None) -> dict:
    """y_{i,e,t} = Σ_{k≠ref} β_k·1[t−E_e=k]·Expo_{i,e} + Σ_{k≠ref} Σ_c γ_{c,k}·1[t−E_e=k]·C_{i,e}
                   + α_{i,e} + δ_{t,e} (+ θ_{ind,t,e}) + ε。

    Expo 與控制變數都在事件前一月（E−1）衡量，再於堆疊樣本內標準化。
    control_mode="full"：控制變數與每個事件時間交乘，允許高 beta、高槓桿、過去 12 個月跌較多的公司
    在事件前後有各自的路徑（斷頭曝險是由過去股價路徑形成的，不控制會在事前期間出現機械性差異）；
    "post"：只放 Post×C。
    stratum：事件前一月衡量的配對格（例如事件前報酬 × 規模分位）；給定時，時間固定效果改為
    「格 × 月 × 事件」，等於只比較同一格內曝險不同的公司。
    回傳事件時間係數、合併後期係數（Post×Expo）與事前趨勢聯合檢定。
    """
    post_controls = post_controls or []
    frames = []
    for e_id, E in enumerate(events):
        base = panel.loc[panel[time] == E - 1, [unit, expo] + post_controls + ([stratum] if stratum else [])].dropna()
        win = panel.loc[(panel[time] >= E + window[0]) & (panel[time] <= E + window[1]),
                        [unit, time, y] + ([extra_fe] if extra_fe else [])]
        m = win.merge(base, on=unit, how="inner")
        m["rel"] = m[time] - E
        m["ev"] = e_id
        frames.append(m)
    st = pd.concat(frames, ignore_index=True)
    st = st.dropna(subset=[y])
    for c in [expo] + post_controls:
        st[c] = (st[c] - st[c].mean()) / (st[c].std() if st[c].std() > 0 else 1)
    st["unit_ev"] = st[unit].astype(str) + "_" + st["ev"].astype(str)
    st["time_ev"] = st[time].astype(str) + "_" + st["ev"].astype(str)
    if stratum:
        st["time_ev"] = st["time_ev"] + "_" + st[stratum].astype(str)
    fe = ["unit_ev", "time_ev"]
    if extra_fe:
        st["xfe_ev"] = st[extra_fe].astype(str) + "_" + st["time_ev"]
        fe = ["unit_ev", "xfe_ev"]
    st["post"] = (st["rel"] >= 0).astype(float)
    ks = [k for k in range(window[0], window[1] + 1) if k != ref]
    new, ctrl = {}, []
    for c in post_controls:
        if control_mode == "full":
            for k in ks:
                new[f"c_{c}_{k}"] = (st["rel"] == k).astype(float) * st[c]
                ctrl.append(f"c_{c}_{k}")
        else:
            new[f"post_x_{c}"] = st["post"] * st[c]
            ctrl.append(f"post_x_{c}")
    for k in ks:
        new[f"ev_{k}"] = (st["rel"] == k).astype(float) * st[expo]
    st = pd.concat([st, pd.DataFrame(new, index=st.index)], axis=1)
    r_path = feols(st, y, [f"ev_{k}" for k in ks] + ctrl, fe=fe, cluster=cluster)
    path_df = pd.DataFrame({"rel": ks, "coef": [r_path["params"].get(f"ev_{k}", np.nan) for k in ks],
                            "se": [r_path["se"].get(f"ev_{k}", np.nan) for k in ks]})
    path_df = pd.concat([path_df, pd.DataFrame({"rel": [ref], "coef": [0.0], "se": [0.0]})]).sort_values("rel")
    path_df["lo"], path_df["hi"] = path_df.coef - 1.96 * path_df.se, path_df.coef + 1.96 * path_df.se
    pre = wald_test(r_path, [f"ev_{k}" for k in ks if k < ref])
    st["post_x_expo"] = st["post"] * st[expo]
    r_pool = feols(st, y, ["post_x_expo"] + ctrl, fe=fe, cluster=cluster)
    return {"path": path_df.reset_index(drop=True), "pooled": tidy(r_pool, "pooled"), "pretrend": pre,
            "n_events": len(events), "n_units": st[unit].nunique(), "nobs": r_path["nobs"]}


REL_BINS = [(-99, -7), (-6, -2), (0, 2), (3, 5), (6, 8), (9, 99)]


def stacked_ddd(panel: pd.DataFrame, crash: list[int], placebo: list[int], y: str, expo: str, window=(-12, 12),
                ref=-1, controls: list[str] | None = None, unit="firm", time="t", cluster="firm",
                stratum: str | None = None) -> dict:
    """股災 vs 平常時期的三重差分（堆疊）：

    y = Σ_k β_k·1[rel=k]·Expo + Σ_k Δ_k·Real·1[rel=k]·Expo + 控制變數×事件時間區間（區分 Real）
        + α_{i,e} + δ_{t,e} + ε
    β_k：平常時期（假事件，沒有股災）曝險高的公司本來的路徑——包含「曝險是過去股價下跌形成的」這種選擇效果；
    Δ_k：股災額外造成的差異。事前趨勢檢定看 Δ_k（k < ref），因為選擇效果在真假事件中都存在，相減後應為 0。
    控制變數與 6 個事件時間區間交乘（而非每一期），避免欄位數過多。
    stratum：同 stacked_event_study，時間固定效果改為「格 × 月 × 事件」。
    """
    controls = controls or []
    frames = []
    for real, evs in [(1, crash), (0, placebo)]:
        for E in evs:
            base = panel.loc[panel[time] == E - 1, [unit, expo] + controls + ([stratum] if stratum else [])].dropna()
            win = panel.loc[(panel[time] >= E + window[0]) & (panel[time] <= E + window[1]), [unit, time, y]]
            m = win.merge(base, on=unit, how="inner")
            m["rel"], m["ev"], m["real"] = m[time] - E, f"{real}_{E}", real
            frames.append(m)
    st = pd.concat(frames, ignore_index=True).dropna(subset=[y])
    for c in [expo] + controls:
        sd = st[c].std()
        st[c] = (st[c] - st[c].mean()) / (sd if sd > 0 else 1)
    st["unit_ev"] = st[unit].astype(str) + "_" + st["ev"]
    st["time_ev"] = st[time].astype(str) + "_" + st["ev"]
    if stratum:
        st["time_ev"] = st["time_ev"] + "_" + st[stratum].astype(str)
    ks = [k for k in range(window[0], window[1] + 1) if k != ref]
    new, ctrl = {}, []
    for k in ks:
        d_k = (st["rel"] == k).astype(float)
        new[f"ev_{k}"] = d_k * st[expo]
        new[f"dd_{k}"] = d_k * st[expo] * st["real"]
    for c in controls:
        for j, (lo, hi) in enumerate(REL_BINS):
            b = ((st["rel"] >= lo) & (st["rel"] <= hi)).astype(float)
            new[f"c_{c}_{j}"] = b * st[c]
            new[f"cr_{c}_{j}"] = b * st[c] * st["real"]
            ctrl += [f"c_{c}_{j}", f"cr_{c}_{j}"]
    post = (st["rel"] >= 0).astype(float)
    new["post_x_expo"] = post * st[expo]
    new["real_post_x_expo"] = post * st[expo] * st["real"]
    new["pre_x_expo"] = (st["rel"] < ref).astype(float) * st[expo]
    new["real_pre_x_expo"] = (st["rel"] < ref).astype(float) * st[expo] * st["real"]
    st = pd.concat([st, pd.DataFrame(new, index=st.index)], axis=1)
    fe = ["unit_ev", "time_ev"]
    r = feols(st, y, [f"ev_{k}" for k in ks] + [f"dd_{k}" for k in ks] + ctrl, fe=fe, cluster=cluster)
    rows = [(k, r["params"].get(f"dd_{k}", np.nan), r["se"].get(f"dd_{k}", np.nan),
             r["params"].get(f"ev_{k}", np.nan), r["se"].get(f"ev_{k}", np.nan)) for k in ks]
    path_df = pd.DataFrame(rows, columns=["rel", "coef", "se", "coef_normal", "se_normal"])
    path_df = pd.concat([path_df, pd.DataFrame({"rel": [ref], "coef": [0.0], "se": [0.0],
                                                "coef_normal": [0.0], "se_normal": [0.0]})]).sort_values("rel")
    path_df["lo"], path_df["hi"] = path_df.coef - 1.96 * path_df.se, path_df.coef + 1.96 * path_df.se
    pre = wald_test(r, [f"dd_{k}" for k in ks if k < ref])
    rp = feols(st, y, ["pre_x_expo", "real_pre_x_expo", "post_x_expo", "real_post_x_expo"] + ctrl, fe=fe, cluster=cluster)
    return {"path": path_df.reset_index(drop=True), "pooled": tidy(rp, "ddd"), "pretrend": pre,
            "n_events": len(crash), "n_units": st[unit].nunique(), "nobs": r["nobs"]}


# ---------------------------------------------------------------- 4. hazard logit
def logit_cluster(df: pd.DataFrame, y: str, x: list[str], cluster: str = "firm"):
    d = df[[y] + x + [cluster]].replace([np.inf, -np.inf], np.nan).dropna()
    x = [c for c in x if d[c].std() > 0]
    X = sm.add_constant(d[x].astype(float), has_constant="add")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = sm.Logit(d[y].astype(float), X).fit(disp=0, maxiter=200, cov_type="cluster",
                                                  cov_kwds={"groups": pd.factorize(d[cluster])[0]})
    return res, d


def auc(y: np.ndarray, s: np.ndarray) -> float:
    y = np.asarray(y, int)
    n1, n0 = y.sum(), len(y) - y.sum()
    if n1 == 0 or n0 == 0:
        return np.nan
    r = stats.rankdata(s)
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def brier(y, p) -> float:
    return float(np.mean((np.asarray(p) - np.asarray(y)) ** 2))


def decile_capture(y, p) -> float:
    y, p = np.asarray(y), np.asarray(p)
    cut = np.quantile(p, 0.9)
    return float(y[p >= cut].sum() / max(y.sum(), 1))


def auc_diff_bootstrap(y, p_base, p_aug, groups, reps: int = 499, seed: int = 0) -> dict:
    """以公司為單位重抽（保留同一公司跨月相關），檢定 AUC(aug) − AUC(base)。"""
    y, p_base, p_aug = map(np.asarray, (y, p_base, p_aug))
    g = pd.factorize(np.asarray(groups))[0]
    idx = pd.Series(np.arange(len(g))).groupby(g).apply(lambda s: s.to_numpy()).to_list()
    rng = np.random.default_rng(seed)
    diffs = np.empty(reps)
    for r in range(reps):
        pick = rng.integers(0, len(idx), len(idx))
        rows = np.concatenate([idx[i] for i in pick])
        diffs[r] = auc(y[rows], p_aug[rows]) - auc(y[rows], p_base[rows])
    d0 = auc(y, p_aug) - auc(y, p_base)
    return {"auc_diff": d0, "lo": float(np.nanpercentile(diffs, 2.5)), "hi": float(np.nanpercentile(diffs, 97.5)),
            "p_one_sided": float(np.mean(diffs <= 0))}


# ---------------------------------------------------------------- 自我測試
def selftest() -> None:
    rng = np.random.default_rng(7)
    # (a) 二維固定效果＋二維群集：真值 β=0.5、γ=−0.3
    nf, nt = 300, 60
    f = np.repeat(np.arange(nf), nt)
    t = np.tile(np.arange(nt), nf)
    a_f, d_t = rng.normal(0, 1, nf), rng.normal(0, 1, nt)
    x1 = 0.5 * a_f[f] + rng.normal(0, 1, nf * nt)          # 與固定效果相關
    x2 = d_t[t] + rng.normal(0, 1, nf * nt)
    y = 0.5 * x1 - 0.3 * x2 + a_f[f] + d_t[t] + rng.normal(0, 1, nf * nt)
    df = pd.DataFrame({"y": y, "x1": x1, "x2": x2, "f": f, "t": t})
    df = df.sample(frac=0.9, random_state=1)                 # 不平衡面板
    r = feols(df, "y", ["x1", "x2"], fe=["f", "t"], cluster=["f", "t"])
    print("FE-OLS:", r["params"].round(3).to_dict(), "se:", r["se"].round(4).to_dict())
    assert abs(r["params"]["x1"] - 0.5) < 0.03 and abs(r["params"]["x2"] + 0.3) < 0.03
    r_ols = feols(df, "y", ["x1", "x2"])                     # 不放固定效果 → x1 有偏
    assert r_ols["params"]["x1"] > 0.7, r_ols["params"]
    # (b) 群集標準誤的涵蓋率：群集內相關時，CR1 的 95% 信賴區間涵蓋率應接近 0.95
    cover = []
    for s in range(200):
        g = np.repeat(np.arange(50), 20)
        xg = rng.normal(0, 1, 50)[g] + rng.normal(0, 1, 1000)
        yg = 1.0 * xg + rng.normal(0, 1, 50)[g] + rng.normal(0, 1, 1000)
        rr = feols(pd.DataFrame({"y": yg, "x": xg, "g": g}), "y", ["x"], cluster="g")
        cover.append(abs(rr["params"]["x"] - 1) < stats.t.ppf(0.975, rr["dof"]) * rr["se"]["x"])
    print("CR1 95% 信賴區間涵蓋率（200 次）:", np.mean(cover))
    assert 0.88 < np.mean(cover) < 0.99
    # (c) 堆疊事件研究：兩次事件、事件後曝險 +1SD → y −0.4，事前 0
    rows = []
    for e, E in enumerate([30, 80]):
        expo = rng.normal(0, 1, 400)
        for k in range(-12, 13):
            yy = rng.normal(0, 1, 400) + (k >= 0) * (-0.4) * expo + 0.2 * k * 0.0
            rows.append(pd.DataFrame({"firm": np.arange(400), "t": E + k, "y": yy, "x": expo}))
    pn = pd.concat(rows)
    # 曝險在 E−1 量測：把 x 放在每列，函式會取 t==E−1 的值
    es = stacked_event_study(pn, [30, 80], "y", "x", window=(-12, 12))
    post = es["path"].query("rel >= 0").coef.mean()
    pre = es["path"].query("rel < -1").coef.mean()
    print(f"事件研究：事後平均 {post:.3f}（真值 −0.4×SD 標準化後約 −0.4）、事前平均 {pre:.3f}、"
          f"事前趨勢 p={es['pretrend']['p']:.3f}、合併係數 {es['pooled'].coef.iloc[0]:.3f}")
    assert -0.5 < post < -0.3 and abs(pre) < 0.08 and es["pretrend"]["p"] > 0.01
    # (d) hazard 與 AUC：真模型含 z，加入 z 的 AUC 應較高
    n = 20000
    g = rng.integers(0, 2000, n)
    x = rng.normal(0, 1, n)
    z = rng.normal(0, 1, n)
    pr = 1 / (1 + np.exp(-(-4 - 0.8 * x + 0.8 * z)))
    yy = rng.binomial(1, pr)
    hz = pd.DataFrame({"y": yy, "x": x, "z": z, "firm": g})
    m1, d1 = logit_cluster(hz, "y", ["x"])
    m2, d2 = logit_cluster(hz, "y", ["x", "z"])
    a1, a2 = auc(d1.y, m1.predict()), auc(d2.y, m2.predict())
    bt = auc_diff_bootstrap(d1.y, m1.predict(), m2.predict(), d1.firm, reps=99)
    print(f"AUC 基準 {a1:.3f}、加入 z {a2:.3f}；差異 {bt['auc_diff']:.3f} [{bt['lo']:.3f}, {bt['hi']:.3f}]；"
          f"logit 係數 {m2.params.round(2).to_dict()}")
    assert a2 > a1 and bt["lo"] > 0 and abs(m2.params["z"] - 0.8) < 0.2
    assert abs(auc([0, 0, 1, 1], [0.1, 0.4, 0.35, 0.8]) - 0.75) < 1e-12
    print("estimators selftest OK")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    if ap.parse_args().selftest:
        selftest()
