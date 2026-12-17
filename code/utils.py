"""共用工具：讀 config、路徑（支援自我測試模式）、logger、月份工具。

自我測試模式：環境變數 E_SELFTEST=1 時，所有 data/ 與 output/ 路徑改到 output/selftest/ 底下，
真實資料夾不會被模擬資料覆蓋。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_config() -> dict:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def selftest_mode() -> bool:
    return os.environ.get("E_SELFTEST") == "1"


def path(key: str) -> Path:
    rel = load_config()["paths"][key]
    p = ROOT / "output" / "selftest" / rel if selftest_mode() else ROOT / rel
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_logger(name: str) -> logging.Logger:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    return logging.getLogger(name)


def month_index(m: pd.Series | pd.Index) -> np.ndarray:
    """'YYYY-MM' 或 Period → 整數月索引（2000-01＝0）。"""
    p = pd.PeriodIndex(pd.Series(m).astype(str), freq="M")
    return (p.year - 2000) * 12 + (p.month - 1)


def index_to_month(i) -> str:
    i = int(i)
    return f"{2000 + i // 12:04d}-{i % 12 + 1:02d}"


def standardize(x: pd.Series) -> pd.Series:
    s = x.std()
    return (x - x.mean()) / s if s and np.isfinite(s) else x * 0.0


# ---------------------------------------------------------------- 樣本市場（上市／上櫃）
# 公開資料寫 TWSE／TPEx，彙總表寫 sii／otc，TEJ 匯出可能寫 上市／上櫃／下市／下櫃 或 TSE／OTC，一律對應成 TWSE、TPEx。
# 已下市（櫃）的公司要對應回原本的市場，否則只做上市時會漏掉下市公司（存活者偏誤）。興櫃不在樣本內。
def normalize_market(x) -> str | None:
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return None
    s = str(x).strip()
    u = s.upper()
    if "興櫃" in s:
        return None
    if u in {"TWSE", "TSE", "SII"} or "市" in s:
        return "TWSE"
    if u in {"TPEX", "OTC", "GTSM"} or "櫃" in s:
        return "TPEx"
    return None


def sample_markets(cfg: dict) -> set[str]:
    """config.yaml 的 sample.markets，例如 [TWSE]＝只做上市、[TPEx]＝只做上櫃、[TWSE, TPEx]＝兩者。"""
    out = {normalize_market(m) for m in cfg["sample"].get("markets", ["TWSE", "TPEx"])} - {None}
    if not out:
        raise SystemExit("config.yaml 的 sample.markets 至少要有 TWSE 或 TPEx")
    return out


def keep_markets(df: pd.DataFrame, cfg: dict, log: logging.Logger | None = None,
                 cols: tuple[str, ...] = ("market_m", "market")) -> pd.DataFrame:
    """依 sample.markets 篩選列。優先用逐月的市場別（market_m，來自每日行情，可處理上櫃轉上市），
    沒有時用公司資料的市場別（market，只有最新一筆）。市場別不明的列會被排除並記錄。"""
    want = sample_markets(cfg)
    if want >= {"TWSE", "TPEx"}:
        return df
    m = pd.Series(None, index=df.index, dtype=object)
    for c in cols:
        if c in df:
            m = m.fillna(df[c].map(normalize_market))
    keep = m.isin(want)
    if log:
        n_unknown = df.loc[m.isna(), "firm"].nunique() if "firm" in df else int(m.isna().sum())
        log.info("樣本市場 %s：保留 %d / %d 列、%d 家公司；市場別不明而排除 %d 家", sorted(want), keep.sum(), len(df),
                 df.loc[keep, "firm"].nunique() if "firm" in df else 0, n_unknown)
    return df[keep].copy()


def winsorize(x: pd.Series, p: float = 0.01) -> pd.Series:
    lo, hi = x.quantile(p), x.quantile(1 - p)
    return x.clip(lo, hi)
