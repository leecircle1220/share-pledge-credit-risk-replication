"""檢查 data/manual/ 的人工檔案格式；有錯就以錯誤結束，避免後面步驟默默用錯資料。

- distress_events_manual.csv（必要，除非只用市場法定義）：firm 四碼、event_date 可解析、event_type 在允許清單；
- crash_events.csv（選用）：month 格式、use 為 0／1；verified 欄若仍是「待核對」會提出警告；
- rf_monthly.csv（選用）：month、rf（年化小數，例如 0.0125）；
- group_override.csv、pledgee_shares.csv、industry_override.csv、delisted_firms.csv（選用）：欄位存在即可。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils import get_logger, load_config, path  # noqa: E402

log = get_logger("check_manual")
REQ = {"crash_events.csv": ["month", "label", "use"], "rf_monthly.csv": ["month", "rf"],
       "group_override.csv": ["firm", "year", "group_id"], "pledgee_shares.csv": ["firm", "month", "pledgee_type", "shares"],
       "industry_override.csv": ["firm", "industry"], "delisted_firms.csv": ["firm"]}


def main() -> None:
    cfg = load_config()
    man, errors = path("manual"), []
    allowed = set(cfg["distress"]["broad_types"]) | {"下市_非財務"}
    f = man / "distress_events_manual.csv"
    if f.exists():
        d = pd.read_csv(f, dtype=str)
        miss = {"firm", "event_date", "event_type", "source"} - set(d.columns)
        if miss:
            errors.append(f"{f.name} 缺欄位 {miss}")
        else:
            bad_t = sorted(set(d.event_type) - allowed)
            bad_f = d.loc[~d.firm.str.fullmatch(r"\d{4}"), "firm"].tolist()
            bad_d = d.loc[pd.to_datetime(d.event_date, errors="coerce").isna(), "event_date"].tolist()
            for msg, bad in [("event_type 不在允許清單", bad_t), ("firm 不是四碼", bad_f), ("日期無法解析", bad_d)]:
                if bad:
                    errors.append(f"{f.name}：{msg}：{bad[:10]}")
            log.info("%s：%d 筆；類型分布 %s", f.name, len(d), d.event_type.value_counts().to_dict())
    else:
        log.warning("沒有 %s：hazard 只能用市場法（Merton PD）定義；範本見 distress_events_TEMPLATE.csv", f.name)
    for name, cols in REQ.items():
        g = man / name
        if not g.exists():
            continue
        d = pd.read_csv(g, dtype=str)
        if set(cols) - set(d.columns):
            errors.append(f"{name} 缺欄位 {set(cols) - set(d.columns)}")
        if name == "crash_events.csv" and "verified" in d and (d.verified == "待核對").any():
            log.warning("crash_events.csv 有 %d 列尚未核對日期", (d.verified == "待核對").sum())
        log.info("%s：%d 列", name, len(d))
    if errors:
        sys.exit("人工檔案有誤：\n" + "\n".join(errors))
    log.info("人工檔案檢查通過")


if __name__ == "__main__":
    main()
