"""S12 3부 시험 측정 비교(판정 아님). 환경 (ㄱ) s12pa, (ㄴ) s12pb, (ㄷ) s12pc의 5조건 × 1회를 같은 조건의 main 5회차와 나란히 둔다.
먼저 환경마다 `.venv/Scripts/python tools/analyze.py "s12pa_*" --out results/env_pilot/a --no-figures`(b, c 같게)를 돌린다.
.venv/Scripts/python tools/s12_pilot.py → results/env_pilot/pilot.md, pilot_runs.csv, fixed_criteria.csv
고정 프레임 기준은 docs/plans/S12_env_recheck.md 결정 4와 변경 1·2(F0~F4)."""
import argparse
import json
import re
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
from cmclab import envstats  # noqa: E402

ENVS = {"a": ("s12pa", "(ㄱ) main과 같은 실행 옵션"), "b": ("s12pb", "(ㄴ) HIGH + 코어 분리 + -corelimit"),
        "c": ("s12pc", "(ㄷ) (ㄴ) + 호스트 고정 프레임")}
F2_DRIFT_MS, F3_EVENT_MS, F1_SHARE = 30.0, 2.0, 0.999
ESCAPE_LOG = re.compile(r"SetThreadAffinity failed")


def _num(value, digits=2):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "-"
    return f"{value:.{digits}f}" if isinstance(value, float) else str(value)


def _int(value, hexa: bool = False) -> str:
    """정수 칸(클래스, 마스크, 스레드 수). 값이 없으면 -."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "-"
    return f"0x{int(value):06x}" if hexa else str(int(value))


def table(head: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *["| " + " | ".join(_num(cell) for cell in row) + " |" for row in rows], ""]


def run_row(env: str, run_dir: Path, per_run: pd.DataFrame) -> dict:
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    label = json.loads((run_dir / "condition.json").read_text(encoding="utf-8"))
    stats_path = run_dir / "env_stats.json"
    stats = json.loads(stats_path.read_text(encoding="utf-8")) if stats_path.exists() else envstats.summarize(run_dir)
    row = {"env": env, "run_id": run_dir.name, "condition_id": label["condition_id"], "verdict": label.get("verdict"),
           "result": manifest.get("result"), "joined_s": (manifest.get("stages_s") or {}).get("host_joined")}
    for role in ("host", "client"):
        placed = (manifest.get("placement") or {}).get(role) or {}
        threads = (manifest.get("threads") or {}).get(role) or {}
        watch = (manifest.get("thread_watch") or {}).get(role) or {}
        log = (run_dir / f"{role}.log").read_text(encoding="utf-8-sig", errors="replace")
        cores = re.search(r"Cores=(\d+)", log)
        frames, clock = stats["frames"][role], stats["clock"][role]
        row |= {f"{role}_priority": placed.get("priority_class"), f"{role}_mask": placed.get("process_mask"),
                f"{role}_outside_before": threads.get("outside_before"), f"{role}_outside_after": threads.get("outside_after"),
                f"{role}_escapes": len(watch.get("escapes", [])) if watch else None, f"{role}_cores": int(cores[1]) if cores else None,
                f"{role}_affinity_fail_lines": len(ESCAPE_LOG.findall(log)),
                f"{role}_real_sd_ms": frames["real_ms"]["sd"], f"{role}_real_p99_ms": frames["real_ms"]["p99"],
                f"{role}_real_max_ms": frames["real_ms"]["max"], f"{role}_world_sd_ms": frames["world_ms"]["sd"],
                f"{role}_over_25ms": frames["over_25ms"], f"{role}_over_50ms": frames["over_50ms"],
                f"{role}_fixed_share": frames.get("fixed_share"), f"{role}_drift_ms": clock["drift_ms"],
                f"{role}_slope_ms_per_s": clock["slope_ms_per_s"], f"{role}_offset_spread_ms": clock["spread_ms"]}
    path = stats["paths"] or {}
    moves = stats["moves_per_frame"] or {}
    row |= {"exact_ping_ms": stats["ping"]["client"]["median"], "path_ms": (path.get("path_ms") or {}).get("median"),
            "up_ms": (path.get("up_ms") or {}).get("median"), "down_ms": (path.get("down_ms") or {}).get("median"),
            "path_pairs": path.get("pairs"), "moves_0": moves.get("0"), "moves_1": moves.get("1"), "moves_2plus": moves.get("2+")}
    if row["exact_ping_ms"] is not None and row["path_ms"] is not None:
        row["ping_minus_path_ms"] = row["exact_ping_ms"] - row["path_ms"]
    match = per_run[per_run["run_id"] == run_dir.name]
    if not match.empty:
        item = match.iloc[0]
        for key in ("rtt_ms", "align_qpc_increasing", "align_offset_spread_ms", "align_host_event_error_ms", "align_client_out_of_range",
                    "trip_excess_ms", "gap_frames_mean", "gap_frames_hist", "corr_sent_per_min", "corr_decided_per_min", "fg_left_ratio"):
            if key in item.index:
                row[key] = item[key]
    return row


def main_rows(conditions: list[str], main_dir: Path, root: Path) -> pd.DataFrame:
    """같은 조건의 main 5회차(판정에 쓴 것). env 값은 원자료에서 같은 함수로 계산한다."""
    per_run = pd.read_csv(main_dir / "per_run.csv")
    per_run = per_run[(per_run["kind"] == "measure") & per_run["condition_id"].isin(conditions)]
    rows = []
    for item in per_run.itertuples():
        stats = envstats.summarize(root / item.run_id)
        path = stats["paths"] or {}
        moves = stats["moves_per_frame"] or {}
        rows.append({"env": "main", "run_id": item.run_id, "condition_id": item.condition_id,
                     "host_real_sd_ms": stats["frames"]["host"]["real_ms"]["sd"], "host_real_p99_ms": stats["frames"]["host"]["real_ms"]["p99"],
                     "host_real_max_ms": stats["frames"]["host"]["real_ms"]["max"], "client_real_sd_ms": stats["frames"]["client"]["real_ms"]["sd"],
                     "client_real_p99_ms": stats["frames"]["client"]["real_ms"]["p99"], "client_real_max_ms": stats["frames"]["client"]["real_ms"]["max"],
                     "host_world_sd_ms": stats["frames"]["host"]["world_ms"]["sd"], "host_fixed_share": stats["frames"]["host"]["fixed_share"],
                     "host_drift_ms": stats["clock"]["host"]["drift_ms"], "client_drift_ms": stats["clock"]["client"]["drift_ms"],
                     "host_offset_spread_ms": stats["clock"]["host"]["spread_ms"], "exact_ping_ms": stats["ping"]["client"]["median"],
                     "path_ms": (path.get("path_ms") or {}).get("median"), "moves_0": moves.get("0"), "moves_2plus": moves.get("2+"),
                     "rtt_ms": item.rtt_ms, "align_offset_spread_ms": item.align_offset_spread_ms,
                     "align_host_event_error_ms": item.align_host_event_error_ms, "trip_excess_ms": getattr(item, "trip_excess_ms", None),
                     "gap_frames_mean": getattr(item, "gap_frames_mean", None), "corr_sent_per_min": getattr(item, "corr_sent_per_min", None)})
    frame = pd.DataFrame(rows)
    if not frame.empty and {"exact_ping_ms", "path_ms"} <= set(frame):
        frame["ping_minus_path_ms"] = frame["exact_ping_ms"] - frame["path_ms"]
    return frame


def fixed_criteria(rows: pd.DataFrame) -> pd.DataFrame:
    """(ㄷ) 회차마다 F1~F4. F0(PktLag 큐와 ExactPing의 시계)은 소스로 통과(docs/analysis/S12_env_check.md 1.2절)."""
    out = []
    for row in rows.itertuples():
        f1 = row.host_fixed_share is not None and row.host_fixed_share >= F1_SHARE and (row.client_fixed_share or 0) <= 0.01
        f2 = abs(row.host_drift_ms) <= F2_DRIFT_MS and abs(row.client_drift_ms) <= F2_DRIFT_MS
        f3 = bool(getattr(row, "align_qpc_increasing", False)) and (getattr(row, "align_host_event_error_ms", 99) <= F3_EVENT_MS) \
            and getattr(row, "align_client_out_of_range", 1) == 0
        f4 = row.result == "ok" and row.verdict == "valid"
        out.append({"run_id": row.run_id, "condition_id": row.condition_id, "host_fixed_share": row.host_fixed_share,
                    "client_fixed_share": row.client_fixed_share, "F1": f1, "host_drift_ms": row.host_drift_ms,
                    "client_drift_ms": row.client_drift_ms, "F2": f2, "align_host_event_error_ms": getattr(row, "align_host_event_error_ms", None),
                    "F3": f3, "verdict": row.verdict, "F4": f4})
    return pd.DataFrame(out)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=REPO / "results" / "env_pilot")
    parser.add_argument("--main", type=Path, default=REPO / "results" / "main")
    parser.add_argument("--root", type=Path, default=REPO / "Runs")
    args = parser.parse_args()
    rows = []
    for env, (prefix, _) in ENVS.items():
        per_path = args.out / env / "per_run.csv"
        per_run = pd.read_csv(per_path) if per_path.exists() else pd.DataFrame(columns=["run_id"])
        for run_dir in sorted(args.root.glob(f"{prefix}_*")):
            if (run_dir / "condition.json").exists() and not re.search(r"_(redo|fail)\d+$", run_dir.name):
                rows.append(run_row(env, run_dir, per_run))
    pilot = pd.DataFrame(rows)
    if pilot.empty:
        print("시험 회차가 없다")
        return 1
    reference = main_rows(sorted(pilot["condition_id"].unique()), args.main, args.root)
    args.out.mkdir(parents=True, exist_ok=True)
    pilot.to_csv(args.out / "pilot_runs.csv", index=False, encoding="utf-8")
    fixed = fixed_criteria(pilot[pilot["env"] == "c"]) if (pilot["env"] == "c").any() else pd.DataFrame()
    if not fixed.empty:
        fixed.to_csv(args.out / "fixed_criteria.csv", index=False, encoding="utf-8")

    lines = ["# S12 시험 측정 비교(판정 아님)", "",
             "환경: " + "; ".join(f"`{prefix}` {text}" for prefix, text in ENVS.values()) + ". 각 5조건 × 60초 × 1회. "
             "main은 같은 조건의 본 측정 5회차(환경 점검 전 측정) 중앙값. 시각은 qpc, 지연은 왕복.", ""]
    lines += ["## 1. 적용 값", ""]
    lines += table(["환경", "회차", "결과/판정", "접속 s", "호스트 클래스/마스크", "클라 클래스/마스크", "접속 뒤 밖 스레드 호스트/클라(다시 건 뒤)",
                    "시행 중 이탈 호스트/클라", "Cores 호스트/클라", "SetThreadAffinity failed 줄"],
                   [[r.env, r.run_id, f"{r.result}/{r.verdict}", r.joined_s,
                     f"{_int(r.host_priority)}/{_int(r.host_mask, True)}", f"{_int(r.client_priority)}/{_int(r.client_mask, True)}",
                     f"{_int(r.host_outside_before)}/{_int(r.client_outside_before)} ({_int(r.host_outside_after)}/{_int(r.client_outside_after)})",
                     f"{_int(r.host_escapes)}/{_int(r.client_escapes)}", f"{_int(r.host_cores)}/{_int(r.client_cores)}",
                     f"{_int(r.host_affinity_fail_lines)}/{_int(r.client_affinity_fail_lines)}"] for r in pilot.itertuples()])
    metrics = [("host_real_sd_ms", "호스트 실시간 간격 sd ms"), ("host_real_p99_ms", "호스트 p99 ms"), ("host_real_max_ms", "호스트 최대 ms"),
               ("client_real_sd_ms", "클라 sd ms"), ("client_real_p99_ms", "클라 p99 ms"), ("client_real_max_ms", "클라 최대 ms"),
               ("host_world_sd_ms", "호스트 월드 delta sd ms"), ("host_fixed_share", "호스트 1/fps(10 ns) 비율"),
               ("host_drift_ms", "호스트 qpc−월드 변화 ms"), ("client_drift_ms", "클라 qpc−월드 변화 ms"),
               ("host_offset_spread_ms", "호스트 qpc−월드 퍼짐 ms"), ("align_offset_spread_ms", "정렬 퍼짐 ms(분석)"),
               ("align_host_event_error_ms", "정렬 사건 오차 ms(분석)"), ("rtt_ms", "실측 왕복 ms(ExactPing 중앙값)"),
               ("path_ms", "qpc 경로(올라감+내려감) 중앙값 ms"), ("ping_minus_path_ms", "ExactPing − 경로 ms"),
               ("moves_0", "이동 0개 호스트 프레임 비율"), ("moves_2plus", "이동 2개 이상 비율"), ("gap_frames_mean", "보정 간격 평균 프레임"),
               ("trip_excess_ms", "trip − RTT ms"), ("corr_sent_per_min", "보낸 보정/분")]
    lines += ["## 2. 조건별 비교", "", "칸: main(5회차 중앙값) | (ㄱ) | (ㄴ) | (ㄷ).", ""]
    for condition in sorted(pilot["condition_id"].unique()):
        body = []
        for key, text in metrics:
            cells = [reference.loc[reference["condition_id"] == condition, key].median() if key in reference else None]
            for env in ENVS:
                match = pilot[(pilot["env"] == env) & (pilot["condition_id"] == condition)]
                cells.append(match.iloc[0][key] if not match.empty and key in match else None)
            body.append([text, *[float(value) if value is not None and not isinstance(value, str) and not pd.isna(value) else value
                                 for value in cells]])
        lines += [f"### `{condition}`", "", *table(["지표", "main", "(ㄱ)", "(ㄴ)", "(ㄷ)"], body)]
        hist = pilot[pilot["condition_id"] == condition][["env", "gap_frames_hist"]] if "gap_frames_hist" in pilot else None
        if hist is not None and hist["gap_frames_hist"].notna().any():
            lines += ["보정 간격 분포(프레임 수: 개수): " + "; ".join(f"{row.env} {row.gap_frames_hist}" for row in hist.itertuples()), ""]
    if not fixed.empty:
        lines += ["## 3. 고정 프레임 비교 조건 기준((ㄷ), 결정 4·변경 1·2)", "",
                  f"F0 PktLag 큐·ExactPing 시계: 소스로 통과(1부 1.2절). F1 호스트 10 ns 비율 ≥ {F1_SHARE}, 클라 ≤ 0.01. "
                  f"F2 |qpc−월드 변화| ≤ {F2_DRIFT_MS:g} ms(60초). F3 정렬(qpc 증가, 사건 오차 ≤ {F3_EVENT_MS:g} ms, 범위 밖 0). F4 결과 ok·판정 valid.", ""]
        lines += table(["회차", "F1 호스트/클라 비율", "F1", "F2 호스트/클라 ms", "F2", "F3 사건 오차 ms", "F3", "판정", "F4"],
                       [[r.run_id, f"{r.host_fixed_share:.4f}/{r.client_fixed_share:.4f}", "O" if r.F1 else "X",
                         f"{r.host_drift_ms:.2f}/{r.client_drift_ms:.2f}", "O" if r.F2 else "X", r.align_host_event_error_ms,
                         "O" if r.F3 else "X", r.verdict, "O" if r.F4 else "X"] for r in fixed.itertuples()])
        ok = bool(fixed[["F1", "F2", "F3", "F4"]].all().all()) and len(fixed) == 5
        lines += [f"**고정 프레임 비교 조건(dfixed): {'넣음' if ok else '넣지 않음'}** "
                  f"({len(fixed)}회차, 모두 통과 {ok}). main2 시작이 11/10 02:00을 넘기면 뺀다(변경 1).", ""]
    (args.out / "pilot.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
