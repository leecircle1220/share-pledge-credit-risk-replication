#!/usr/bin/env bash
# 一鍵執行（等同 python main.py "$@"）。常用：
#   bash run_all.sh --selftest   不需資料，以模擬資料檢查全部程式（約 3 分鐘）
#   bash run_all.sh --download   下載公開資料、清理、分析（需網路；股價約 1 天，逐公司逐月的董監持股約需兩週，
#                                先看 data/raw/MANUAL_DOWNLOAD.md 第 2 節的省力替代）
#   bash run_all.sh --tej        以 TEJ 匯出檔取代下載與清理
#   bash run_all.sh              資料已在 data/intermediate 時，只跑建構與分析
set -euo pipefail
cd "$(dirname "$0")"
python main.py "$@"
