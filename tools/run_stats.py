"""한 회차의 frame·net·정렬·run_info 통계를 출력한다. 두 개 이상 주면 표로 나란히 비교한다."""
import argparse
import csv
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

RUNS = Path(__file__).resolve().parent.parent / "Runs"
TRIAL_LOG = ("CmcLab trial begin", "CmcLab trial end")
SLOW_FRAME_S = 0.025
# 행을 쓰는 자리에 따른 world_s 종류. docs/data_schema.md 표와 같다.
S3_WORLD_S = {"host": {"srv_move": "previous_frame", "srv_judge": "previous_frame",
                       "srv_send": "same_frame", "srv_force": "same_frame", "srv_inject": "same_frame",
                       "base_srv_apply": "same_frame"},
              "client": {"cli_send": "same_frame", "cli_resp": "previous_frame",
                         "cli_adjust": "previous_frame", "cli_replay": "same_frame", "cli_input": "same_frame",
                         "cli_pose": "same_frame", "base_cli_send": "same_frame", "base_cli_recv": "previous_frame"}}
CORRECTION_KINDS = ("correction_decided", "forced", "force_client_update")


def rows(run_dir: Path, name: str) -> list[dict]:
    path = run_dir / f"{name}.csv"
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * p))]


def frame_stats(run_dir: Path, role: str) -> dict:
    trial = [row for row in rows(run_dir, f"{role}_frame") if row["trial_phase"] == "trial"]
    deltas = [float(row["real_delta_s"]) for row in trial[1:]]
    span = float(trial[-1]["qpc_s"]) - float(trial[0]["qpc_s"])
    return {"frames": len(trial), "mean_fps": (len(trial) - 1) / span,
            "real_delta_ms_min": min(deltas) * 1e3, "real_delta_ms_median": statistics.median(deltas) * 1e3,
            "real_delta_ms_p95": percentile(deltas, 0.95) * 1e3, "real_delta_ms_max": max(deltas) * 1e3,
            "over_25ms": sum(delta > SLOW_FRAME_S for delta in deltas)}


def net_stats(run_dir: Path, role: str) -> dict:
    trial = [row for row in rows(run_dir, f"{role}_net") if row["trial_phase"] == "trial"]
    exact = [float(row["exact_ping_ms"]) for row in trial]
    lag = [float(row["avg_lag_s"]) * 1e3 for row in trial]
    return {"samples": len(trial), "exact_ping_ms_mean": statistics.mean(exact), "exact_ping_ms_min": min(exact),
            "exact_ping_ms_max": max(exact), "avg_lag_ms_mean": statistics.mean(lag),
            "avg_lag_ms_min": min(lag), "avg_lag_ms_max": max(lag),
            "stat_ping_ms_last": int(trial[-1]["stat_ping_ms"])}


def event(run_dir: Path, role: str, name: str) -> dict:
    return next(row for row in rows(run_dir, f"{role}_event") if row["event"] == name)


def alignment(run_dir: Path) -> dict:
    def gap_ms(recv: dict, send: dict) -> float:
        return (float(recv["qpc_s"]) - float(send["qpc_s"])) * 1e3

    report = event(run_dir, "host", "flush_report_recv")
    return {"start_host_to_client_ms": gap_ms(event(run_dir, "client", "trial_start_recv"),
                                              event(run_dir, "host", "trial_start_send")),
            "end_host_to_client_ms": gap_ms(event(run_dir, "client", "trial_end_recv"),
                                            event(run_dir, "host", "trial_end_send")),
            "report_client_to_host_ms": (float(report["qpc_s"]) - float(report["value"])) * 1e3}


def world_s_in_frame(run_dir: Path, role: str, name: str) -> dict:
    """사건 행의 world_s가 같은 frame의 frame 표 값인지, 직전 frame의 값인지 본다."""
    row = event(run_dir, role, name)
    by_frame = {int(frame["frame"]): frame["world_s"] for frame in rows(run_dir, f"{role}_frame")}
    number = int(row["frame"])
    same, previous = by_frame.get(number), by_frame.get(number - 1)
    verdict = "same_frame" if row["world_s"] == same else "previous_frame" if row["world_s"] == previous else "neither"
    return {"event_world_s": row["world_s"], "frame_table_same": same, "frame_table_previous": previous,
            "verdict": verdict}


def qpc_world_offset(run_dir: Path, role: str) -> dict:
    """frame 표의 qpc_s − world_s. 일정하면 world_s가 실시간을 그대로 따라간다는 뜻이다."""
    offsets = [float(row["qpc_s"]) - float(row["world_s"]) for row in rows(run_dir, f"{role}_frame")
               if row["trial_phase"] == "trial"]
    middle = statistics.median(offsets)
    return {"median_s": middle, "min_ms": (min(offsets) - middle) * 1e3, "max_ms": (max(offsets) - middle) * 1e3}


def log_lines_in_trial(run_dir: Path, role: str) -> list[str]:
    """시행 중 찍힌 로그 줄. 로그 표시 두 줄 사이다."""
    lines = (run_dir / f"{role}.log").read_text(encoding="utf-8-sig", errors="replace").splitlines()
    begin = next(index for index, line in enumerate(lines) if TRIAL_LOG[0] in line)
    end = next(index for index, line in enumerate(lines) if TRIAL_LOG[1] in line)
    return lines[begin + 1:end]


def trial_frames(run_dir: Path, role: str) -> set[int]:
    """행을 시행 구간으로 자를 때 쓴다. 표에 phase 열을 두지 않고 frame으로 join한다."""
    return {int(row["frame"]) for row in rows(run_dir, f"{role}_frame") if row["trial_phase"] == "trial"}


def in_frames(table: list[dict], frames: set[int]) -> list[dict]:
    return [row for row in table if int(row["frame"]) in frames]


def tally(table: list[dict], column: str) -> dict:
    return dict(sorted(Counter(row[column] for row in table).items()))


def s3_world_s(run_dir: Path, role: str, name: str) -> dict:
    by_frame = {int(frame["frame"]): frame["world_s"] for frame in rows(run_dir, f"{role}_frame")}
    table = rows(run_dir, f"{role}_{name}")
    same = sum(row["world_s"] == by_frame.get(int(row["frame"])) for row in table)
    previous = sum(row["world_s"] == by_frame.get(int(row["frame"]) - 1) for row in table)
    return {"rows": len(table), "same_frame": same, "previous_frame": previous, "expected": S3_WORLD_S[role][name]}


def s3_summary(run_dir: Path) -> dict | None:
    """S3 표 요약. 지표 계산은 S7이 한다. 분포는 시행 구간만 본다. 계측을 끈 회차는 None이다."""
    if not (run_dir / "host_srv_send.csv").exists():
        return None
    host, client = trial_frames(run_dir, "host"), trial_frames(run_dir, "client")
    move = in_frames(rows(run_dir, "host_srv_move"), host)
    judge = in_frames(rows(run_dir, "host_srv_judge"), host)
    send = in_frames(rows(run_dir, "host_srv_send"), host)
    replay = in_frames(rows(run_dir, "client_cli_replay"), client)
    sent = in_frames(rows(run_dir, "client_cli_send"), client)
    corr_sent = [float(row["world_s"]) for row in send if row["result"] == "corr_sent"]
    all_move = rows(run_dir, "host_srv_move")
    correction_frames = {row["frame"] for row in judge if row["result"] in CORRECTION_KINDS}
    return {
        "start_loc_cm": [float(all_move[0][f"client_loc_{axis}"]) for axis in "xyz"] if all_move else None,
        "rows_all": {f"{role}_{name}": len(rows(run_dir, f"{role}_{name}"))
                     for role, names in S3_WORLD_S.items() for name in names},
        "move": {"type": tally(move, "move_type"), "result": tally(move, "result"),
                 "dt_clamped": sum(row["dt_clamped"] == "1" for row in move)},
        "judge": {"result": tally(judge, "result"),
                  "disagree_below_mpes": sum(row["result"] == "correction_decided" and row["mode_mismatch"] == "0"
                                             and float(row["loc_diff_sq"]) <= float(row["mpes_cm2"]) for row in judge),
                  "disagree_good_above_mpes": sum(row["result"] == "good"
                                                  and float(row["loc_diff_sq"]) > float(row["mpes_cm2"]) for row in judge),
                  "overwrites": dict(Counter(f"{row['overwritten_kind']}->{row['result']}"
                                             for row in judge if row["overwrote"] == "1")),
                  "overwrites_previous_frame": sum(row["overwrote"] == "1" and row["overwritten_same_frame"] == "0"
                                                   for row in judge),
                  "skipped_after_correction_same_frame": sum(row["result"] == "skipped_delay_bounds"
                                                             and row["frame"] in correction_frames for row in judge),
                  "update_time_equal": sum(row["update_time_equal"] == "1" for row in judge)},
        "send": {"result": tally(send, "result"), "frames_without_call": len(host - {int(row["frame"]) for row in send}),
                 "corr_sent_min_gap_s": min((b - a for a, b in zip(corr_sent, corr_sent[1:])), default=None),
                 "threshold_s": tally([row for row in send if row["result"].startswith("corr")], "threshold_s")},
        "replay": {"count": tally(replay, "replay_count"), "corrections": tally(replay, "corrections")},
        "client_send": {"type": tally(sent, "move_type"), "merged_moves": tally(sent, "merged_moves")},
        "world_s": {name: s3_world_s(run_dir, role, name) for role, names in S3_WORLD_S.items() for name in names},
    }


def summarize(run_id: str) -> dict:
    run_dir = RUNS / run_id
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    out = {"result": manifest["result"], "problems": manifest.get("problems"), "kind": manifest.get("kind"),
           "pin_qos": manifest["args"]["pin_qos"], "stopped": manifest["stopped"],
           "trial": manifest.get("trial"), "foreground": manifest.get("foreground")}
    for role in ("host", "client"):
        out[f"{role}_frame"] = frame_stats(run_dir, role)
        out[f"{role}_net"] = net_stats(run_dir, role)
        out[f"{role}_meta"] = json.loads((run_dir / f"{role}_meta.json").read_text(encoding="utf-8"))
        in_trial = log_lines_in_trial(run_dir, role)
        out[f"{role}_log_lines_in_trial"] = {"count": len(in_trial), "lines": in_trial[:10]}
        info = rows(run_dir, f"{role}_run_info")[0]
        out[f"{role}_run_info"] = {key: value for key, value in info.items() if key != "command_line"}
    out["alignment"] = alignment(run_dir)
    out["world_s_check"] = {"client_rpc_trial_start_recv": world_s_in_frame(run_dir, "client", "trial_start_recv"),
                            "client_rpc_trial_end_recv": world_s_in_frame(run_dir, "client", "trial_end_recv"),
                            "host_rpc_flush_report_recv": world_s_in_frame(run_dir, "host", "flush_report_recv"),
                            "host_timer_trial_start_send": world_s_in_frame(run_dir, "host", "trial_start_send"),
                            "host_timer_trial_end_send": world_s_in_frame(run_dir, "host", "trial_end_send"),
                            "host_qpc_minus_world": qpc_world_offset(run_dir, "host"),
                            "client_qpc_minus_world": qpc_world_offset(run_dir, "client")}
    out["s3"] = s3_summary(run_dir)
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_ids", nargs="+")
    run_ids = parser.parse_args().run_ids
    if len(run_ids) == 1:
        print(json.dumps(summarize(run_ids[0]), indent=2, ensure_ascii=False))
        return 0
    print("| 회차 | QoS 고정 | 역할 | 평균 fps | 최소 ms | 중앙 ms | 95% ms | 최대 ms | 25 ms 초과 | 왕복 평균 ms |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for run_id in run_ids:
        data = summarize(run_id)
        for role in ("host", "client"):
            frame, net = data[f"{role}_frame"], data[f"{role}_net"]
            print(f"| {run_id} | {data['pin_qos']} | {role} | {frame['mean_fps']:.3f} | {frame['real_delta_ms_min']:.2f} | "
                  f"{frame['real_delta_ms_median']:.2f} | {frame['real_delta_ms_p95']:.2f} | "
                  f"{frame['real_delta_ms_max']:.2f} | {frame['over_25ms']} | {net['exact_ping_ms_mean']:.1f} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
