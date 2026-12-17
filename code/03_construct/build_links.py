"""以董監交叉任職推估企業集團（TEJ 集團資料的公開替代）。

公開資訊觀測站的董監持股資料列出每位董監的姓名；法人董監（例如「○○投資股份有限公司」）
同時出現在多家上市櫃公司，代表這些公司受同一法人控制或有交叉持股。做法：
1. 每年取各公司的法人董監名稱（名稱含「公司」「投資」「基金會」等關鍵字）；
2. 同一年有相同法人董監的公司相連；公司本身擔任另一家公司法人董監也相連；
3. 以 union-find 取連通元件作為集團代碼。
若之後取得 TEJ 集團代碼或中華徵信所《台灣地區集團企業研究》，放到 data/manual/group_override.csv
（欄位 firm, year, group_id），會覆蓋推估結果。

輸入：data/intermediate/pledge_monthly.csv、firm_info.csv
輸出：data/final/firm_links.csv（firm, year, group_id, group_size, industry）
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import get_logger, path  # noqa: E402

log = get_logger("build_links")
CORP_KEYWORDS = ["公司", "投資", "基金會", "實業", "控股", "Co.", "Ltd", "Inc"]
EXCLUDE_KEYWORDS = ["國家發展基金", "財政部", "勞動部", "勞工保險", "郵政", "退休基金", "公務人員", "銀行"]


def normalize(name: str) -> str:
    """去掉公司型態字樣與代表人，方便比對法人董監名稱與上市櫃公司名稱。"""
    s = str(name).split("代表人")[0]
    for k in ["股份有限公司", "有限公司", "(股)", "（股）", "公司", " ", "\u3000"]:
        s = s.replace(k, "")
    return s.strip()


def is_corporate(name: str) -> bool:
    name = str(name)
    return any(k in name for k in CORP_KEYWORDS) and not any(k in name for k in EXCLUDE_KEYWORDS)


class UnionFind:
    def __init__(self):
        self.p: dict = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def build(pledge: pd.DataFrame, info: pd.DataFrame) -> pd.DataFrame:
    d = pledge[["firm", "month", "holder"] + (["holder_corp"] if "holder_corp" in pledge else [])].copy()
    d["year"] = d["month"].str[:4].astype(int)
    corp = d["holder"].map(is_corporate)
    if "holder_corp" in d:       # TEJ 標示的法人董監（身份代碼「-」），名稱不含關鍵字的法人也能納入
        corp = corp | (d["holder_corp"] == 1) & ~d["holder"].astype(str).map(lambda x: any(k in x for k in EXCLUDE_KEYWORDS))
    d = d[corp].drop_duplicates(["firm", "year", "holder"])
    name2firm = {normalize(n): f for n, f in zip(info["name"].astype(str), info["firm"].astype(str))}
    if "name_full" in info:      # 法人董監多以公司全名出現，也用全名比對
        name2firm.update({normalize(n): f for n, f in zip(info["name_full"].astype(str), info["firm"].astype(str))
                          if n and n != "nan"})
    rows = []
    for year, g in d.groupby("year"):
        uf = UnionFind()
        firms = info["firm"].astype(str).tolist()
        for f in firms:
            uf.find(f)
        for holder, h in g.groupby("holder"):
            fs = h["firm"].astype(str).unique().tolist()
            for f in fs[1:]:
                uf.union(fs[0], f)
            # 法人董監本身是上市櫃公司（母公司）
            fid = name2firm.get(normalize(holder))
            if fid is not None:
                for f in fs:
                    uf.union(fid, f)
        roots = {f: uf.find(f) for f in firms}
        rows.append(pd.DataFrame({"firm": list(roots), "year": year, "group_id": list(roots.values())}))
    out = pd.concat(rows, ignore_index=True)
    out["group_size"] = out.groupby(["year", "group_id"])["firm"].transform("size")
    out["group_id"] = "G" + out["group_id"].astype(str)
    return out.merge(info[["firm", "industry"]], on="firm", how="left")


def main() -> None:
    pledge = pd.read_csv(path("intermediate") / "pledge_monthly.csv", dtype={"firm": str})
    info = pd.read_csv(path("intermediate") / "firm_info.csv", dtype={"firm": str})
    out = build(pledge, info)
    ov = path("manual") / "group_override.csv"
    if ov.exists():
        o = pd.read_csv(ov, dtype={"firm": str, "group_id": str})
        out = out.merge(o, on=["firm", "year"], how="left", suffixes=("", "_ov"))
        out["group_id"] = out["group_id_ov"].fillna(out["group_id"])
        out = out.drop(columns=["group_id_ov"])
        out["group_size"] = out.groupby(["year", "group_id"])["firm"].transform("size")
        log.info("已套用 group_override.csv（%d 列）", len(o))
    f = path("final") / "firm_links.csv"
    out.to_csv(f, index=False)
    multi = out[out.group_size >= 2]
    log.info("寫出 %s；平均每年 %.0f 個多公司集團，涵蓋 %.1f%% 公司", f,
             multi.groupby("year").group_id.nunique().mean(), 100 * len(multi) / len(out))


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    main()
