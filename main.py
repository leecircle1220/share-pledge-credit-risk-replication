"""主程式：依序執行全部步驟，任何一步失敗即停止，並記錄每步耗時到 output/logs/runtime.json。

用法
  python main.py --selftest     不需網路、不需任何資料：產生模擬資料，跑 03–05 全部步驟並檢查結果（約 2 分鐘）
  python main.py                以 data/intermediate 既有的清理後資料跑 03–05（資料已備妥時）
  python main.py --download     先跑 01 下載與 02 清理，再跑 03–05（需要網路；公開資訊觀測站與證交所會限速）
  python main.py --tej          以 TEJ 匯出檔取代 01–02（見 docs/tej_alternative.md）
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
C = "code"
DOWNLOAD = [
    ("01_company_list", f"{C}/01_download/download_company_list.py"),
    ("01_prices", f"{C}/01_download/download_prices.py"),
    ("01_pledge", f"{C}/01_download/download_mops_pledge.py"),
    ("01_financials", f"{C}/01_download/download_mops_financials.py"),
    ("01_distress_lists", f"{C}/01_download/download_distress_lists.py"),
]
CLEAN = [
    ("01_check_manual", f"{C}/01_download/check_manual.py"),
    ("02_clean_prices", f"{C}/02_clean/clean_prices.py"),
    ("02_clean_pledge", f"{C}/02_clean/clean_pledge.py"),
    ("02_clean_financials", f"{C}/02_clean/clean_financials.py"),
    ("02_clean_events", f"{C}/02_clean/clean_events.py"),
]
TEJ = [("02_import_tej", f"{C}/02_clean/import_tej.py"), ("02_clean_events", f"{C}/02_clean/clean_events.py")]
CORE = [
    ("03_margin_call", f"{C}/03_construct/margin_call.py"),
    ("03_merton_dd", f"{C}/03_construct/merton_dd.py"),
    ("03_links", f"{C}/03_construct/build_links.py"),
    ("03_firm_month", f"{C}/03_construct/build_firm_month.py"),
    ("04_call_prob_validation", f"{C}/04_analysis/call_prob_validation.py"),
    ("04_panel_fe", f"{C}/04_analysis/panel_fe.py"),
    ("04_crash_event_study", f"{C}/04_analysis/crash_event_study.py"),
    ("04_hazard_ews", f"{C}/04_analysis/hazard_ews.py"),
    ("04_collateral_stress", f"{C}/04_analysis/collateral_stress.py"),
    ("04_contagion", f"{C}/04_analysis/contagion.py"),
    ("05_tables_figures", f"{C}/05_output/make_tables_figures.py"),
]
UNIT = [
    ("00_unit_estimators", f"{C}/04_analysis/estimators.py", ["--selftest"]),
    ("00_unit_call_prob", f"{C}/03_construct/call_prob.py", ["--selftest"]),
    ("00_unit_margin_call", f"{C}/03_construct/margin_call.py", ["--selftest"]),
    ("00_unit_merton_dd", f"{C}/03_construct/merton_dd.py", ["--selftest"]),
]


def run(steps, logdir: Path, env: dict, timing: dict) -> None:
    for item in steps:
        name, prog = item[0], item[1]
        args = item[2] if len(item) > 2 else []
        t0 = time.time()
        log = logdir / f"{name}.log"
        with open(log, "w", encoding="utf-8") as f:
            r = subprocess.run([sys.executable, prog, *args], cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT)
        timing[name] = round(time.time() - t0, 1)
        print(f"{name:<24} {timing[name]:>7.1f} 秒  {'OK' if r.returncode == 0 else '失敗'}")
        if r.returncode != 0:
            print(f"步驟 {name} 失敗，請看 {log.relative_to(ROOT)}")
            print(log.read_text(encoding="utf-8")[-3000:])
            sys.exit(1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--tej", action="store_true")
    a = ap.parse_args()
    env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "VECLIB_MAXIMUM_THREADS": "1", "PYTHONHASHSEED": "0"}
    timing: dict = {}
    if a.selftest:
        env["E_SELFTEST"] = "1"
        logdir = ROOT / "output" / "selftest" / "logs"
        logdir.mkdir(parents=True, exist_ok=True)
        run(UNIT + [("00_simulate", f"{C}/selftest/simulate.py")] + CORE +
            [("06_check_selftest", f"{C}/selftest/check_results.py")], logdir, env, timing)
    else:
        logdir = ROOT / "output" / "logs"
        logdir.mkdir(parents=True, exist_ok=True)
        steps = (DOWNLOAD + CLEAN if a.download else TEJ if a.tej else [CLEAN[0]]) + CORE
        run(steps, logdir, env, timing)
    timing["total"] = round(sum(v for k, v in timing.items()), 1)
    (logdir / "runtime.json").write_text(json.dumps(timing, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"全部完成，共 {timing['total']} 秒；紀錄在 {logdir.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
