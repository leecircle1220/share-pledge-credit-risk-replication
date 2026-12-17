"""下載共用：固定間隔、重試、快取（已存在的檔案不重抓），可中斷續傳。"""
from __future__ import annotations

import time
from pathlib import Path

import requests

HEADERS = {"User-Agent": "Mozilla/5.0 (research replication package)"}


def fetch(url: str, out: Path, params: dict | None = None, data: dict | None = None, sleep: float = 3.0,
          retries: int = 4, min_bytes: int = 50) -> Path | None:
    """GET（或有 data 時 POST）url，存到 out。out 已存在就跳過。失敗回傳 None，不中斷整批下載。"""
    if out.exists() and out.stat().st_size >= min_bytes:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    for k in range(retries):
        try:
            r = (requests.post(url, data=data, headers=HEADERS, timeout=60) if data is not None
                 else requests.get(url, params=params, headers=HEADERS, timeout=60))
            time.sleep(sleep)
            if r.status_code == 200 and len(r.content) >= min_bytes:
                out.write_bytes(r.content)
                return out
        except requests.RequestException:
            pass
        time.sleep(sleep * (2 ** k))          # 被限速時退避
    return None
