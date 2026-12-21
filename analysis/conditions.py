"""회차의 조건 값과 조건 이름. S4~S6이 manifest에 넣을 값을 읽는 곳은 여기 한 곳이다."""
import math
from pathlib import Path

import pandas as pd


def _number(text) -> float:
    """run_info의 숫자 칸. 옛 회차나 시험용 가짜에 없으면 NaN이다."""
    try:
        return float(text)
    except (TypeError, ValueError):
        return math.nan


def _pattern(manifest: dict, extra: list[str]) -> str:
    """S4 입력 파일의 머리 주석 `pattern=`. 없으면 S3 시험 입력이거나 입력 없음이다."""
    meta = (manifest.get("input_file") or {}).get("meta") or []
    found = next((line.split("=", 1)[1] for line in meta if line.startswith("pattern=")), None)
    return found or ("test_input" if any("TestInputPeriodSeconds" in text for text in extra) else "none")


def condition(run) -> dict:
    """실효 값은 호스트 run_info에서 읽는다. 인자가 None이면 기본값이고 그 값이 run_info에 있다."""
    args, manifest, info = run.args, run.manifest, run.info("host")
    extra = sorted(args.get("extra_host_args", []) + args.get("extra_client_args", []))
    return {"run_id": run.id, "kind": manifest.get("kind"), "block": manifest.get("block"),
            "set": manifest.get("set"), "group": manifest.get("group"), "rep": manifest.get("rep"), "order": manifest.get("order"),
            "condition_id": manifest.get("condition_id"), "inject_mode": args.get("inject_mode") or "None",
            "inject_delta": args.get("inject_delta"), "inject_start": args.get("inject_start"),
            "inject_duration": args.get("inject_duration"), "inject_period": args.get("inject_period"),
            "inject_count": args.get("inject_count"), "input_file": Path((manifest.get("input_file") or {}).get("path", "")).stem, "pattern": _pattern(manifest, extra),
            "predict": manifest.get("predict", "cmc"), "set_rtt_ms": args["rtt_ms"], "set_loss_pct": args["loss_pct"],
            "set_host_fps": args["host_fps"], "set_client_fps": args["client_fps"],
            "mpes_cm2": round(float(info["mpes_cm2"]), 6), "adj_interval_s": round(float(info["adj_interval_s"]), 6),
            "capsule_radius_cm": _number(info.get("capsule_radius_cm")),
            "engine_logs": bool(args.get("engine_logs")), "instrument": run.instrumented,
            "extra_args": " ".join(extra)}


def in_block(frame: pd.DataFrame, tag: str) -> pd.DataFrame:
    """그 블록 태그가 붙은 회차. 태그가 하나도 없는 표(S6 전 회차)는 그대로 돌려준다."""
    if "block" not in frame or frame["block"].isna().all():
        return frame
    return frame[frame["block"].fillna("").astype(str).str.split(",").map(lambda tags: tag in tags)]


def condition_key(row) -> str:
    """condition_id가 있으면 그것, 없으면 파라미터로 만든 이름."""
    if isinstance(row["condition_id"], str) and row["condition_id"]:
        return row["condition_id"]
    parts = [f"rtt{row['set_rtt_ms']:g}", f"loss{row['set_loss_pct']:g}", f"h{row['set_host_fps']:g}",
             f"c{row['set_client_fps']:g}", f"mpes{row['mpes_cm2']:g}", f"adj{row['adj_interval_s']:g}"]
    for column, default in (("inject_mode", "None"), ("pattern", "none"), ("predict", "cmc")):
        if row[column] != default:
            parts.append(str(row[column]))
    for column in ("inject_delta", "inject_start", "inject_duration", "inject_period", "inject_count", "input_file"):
        if pd.notna(row[column]) and row[column] != "":
            parts.append(f"{column}={row[column]}")
    if not row["instrument"]:
        parts.append("noinst")
    if row["engine_logs"]:
        parts.append("logs")
    if row["extra_args"]:
        parts.append(row["extra_args"].replace("-ExecCmds=", "").replace("-CmcLab.", "").replace(" ", "_"))
    return " ".join(parts)
