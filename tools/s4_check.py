"""S4 검증 표를 Markdown으로 출력한다. 지표 계산은 S7이 한다. 여기서는 도구가 맞는지만 본다."""
import argparse
import json
import math
import sys

from run_stats import RUNS, in_frames, percentile, rows, trial_frames


def vec(row: dict, prefix: str) -> tuple[float, float, float]:
    return tuple(float(row[f"{prefix}_{axis}"]) for axis in "xyz")


def track(run_id: str) -> list[tuple]:
    """(t, x, y, z). cli_input의 경과 시간에 cli_send의 New 끝 위치를 프레임으로 붙인다."""
    run_dir = RUNS / run_id
    t_by_frame = {row["frame"]: float(row["t_s"]) for row in rows(run_dir, "client_cli_input")}
    return [(t_by_frame[row["frame"]], *vec(row, "saved_end_loc")) for row in rows(run_dir, "client_cli_send")
            if row["move_type"] == "New" and row["frame"] in t_by_frame]


def corrections(run_id: str) -> tuple[list[dict], list[dict]]:
    run_dir = RUNS / run_id
    frames = trial_frames(run_dir, "host")
    return in_frames(rows(run_dir, "host_srv_judge"), frames), in_frames(rows(run_dir, "host_srv_send"), frames)


def repro_row(a: str, b: str) -> str:
    left, right = track(a), track(b)
    gaps, j = [], 0
    for t, *pos in left:
        while j + 2 < len(right) and right[j + 1][0] < t:
            j += 1
        t0, t1 = right[j][0], right[j + 1][0]
        if not t0 <= t <= t1:
            continue
        w = (t - t0) / (t1 - t0)
        gaps.append(math.dist(pos, [right[j][k] + w * (right[j + 1][k] - right[j][k]) for k in (1, 2, 3)]))
    decided = [sum(row["result"] == "correction_decided" for row in corrections(run)[0]) for run in (a, b)]
    sent = [sum(row["result"] == "corr_sent" for row in corrections(run)[1]) for run in (a, b)]
    return (f"| {a} / {b} | {len(gaps)} | {max(gaps):.3f} | {sum(gaps) / len(gaps):.3f} | {percentile(gaps, 0.95):.3f} "
            f"| {decided} | {sent} |")


def inject_row(run_id: str) -> str:
    run_dir = RUNS / run_id
    injected = rows(run_dir, "host_srv_inject")
    moves = rows(run_dir, "host_srv_move")
    steps = [(int(row["frame"]), float(row["new_speed"])) for row in injected]
    base = float(injected[0]["prev_speed"]) if injected else float(moves[0]["max_walk_speed"])
    wrong = 0
    for move in moves:
        expected = base
        for frame, speed in steps:
            if frame < int(move["frame"]):
                expected = speed
        wrong += abs(float(move["max_walk_speed"]) - expected) > 1e-3
    first_gap = [min((int(m["frame"]) - frame for m in moves if int(m["frame"]) > frame), default=-1) for frame, _ in steps]
    judge, send = corrections(run_id)
    after = [row for row in judge if not steps or int(row["frame"]) > steps[0][0]]
    decided = [float(row["loc_diff_cm"]) for row in after if row["result"] == "correction_decided"]
    sent_times = [float(row["qpc_s"]) for row in send if row["result"] == "corr_sent"]
    gaps = [b - a for a, b in zip(sent_times, sent_times[1:])]
    client_speeds = sorted({row["client_max_walk_speed"] for row in rows(run_dir, "client_cli_input")})
    force = in_frames(rows(run_dir, "host_srv_force"), trial_frames(run_dir, "host"))
    return (f"| {run_id} | {len(injected)} | {wrong} | {first_gap[:2]} | {len(decided)} "
            f"| {max(decided, default=0):.2f} | {percentile(decided, 0.95) if decided else 0:.2f} "
            f"| {sum(row['large_correction'] == '1' for row in after)} | {len(sent_times)} "
            f"| {sum(row['result'] == 'corr_dropped' for row in send)} | {sum(gaps) / len(gaps) if gaps else 0:.4f} "
            f"| {client_speeds} | {len(force)} |")


def replay_residuals(run_id: str) -> list[tuple]:
    """(qpc, 재실행 직후 오차 cm). cli_replay.last_ts 이동의 서버 위치와 비교한다(docs/data_schema.md)."""
    run_dir = RUNS / run_id
    server = {row["client_ts"]: vec(row, "server_loc_after") for row in rows(run_dir, "host_srv_move")
              if row["result"] == "processed"}
    return [(float(row["qpc_s"]), math.dist(vec(row, "after_loc"), server[row["last_ts"]]))
            for row in rows(run_dir, "client_cli_replay") if row["last_ts"] in server]


def pulse_report(run_id: str) -> list[str]:
    run_dir = RUNS / run_id
    injected = rows(run_dir, "host_srv_inject")
    judge, _ = corrections(run_id)
    residuals = replay_residuals(run_id)
    decided = [(float(row["qpc_s"]), float(row["loc_diff_cm"])) for row in judge if row["result"] == "correction_decided"]
    out = ["| 펄스 | 켜진 프레임 수 | 이 펄스 보정 결정 | 오차 최대(cm) | 끈 뒤 마지막 보정까지(초) | 다음 펄스 전 보정 없는 구간(초) | 마지막 재실행 직후 오차(cm) |",
           "|---|---|---|---|---|---|---|"]
    ons = [row for row in injected if row["action"] == "on"]
    offs = [row for row in injected if row["action"] == "off"]
    for index, (on, off) in enumerate(zip(ons, offs)):
        start, stop = float(on["qpc_s"]), float(off["qpc_s"])
        limit = float(ons[index + 1]["qpc_s"]) if index + 1 < len(ons) else math.inf
        inside = [item for item in decided if start <= item[0] < limit]
        last = inside[-1][0] if inside else stop
        tail = [value for qpc, value in residuals if start <= qpc < limit]
        end = limit if limit < math.inf else max(float(row["qpc_s"]) for row in rows(run_dir, "host_frame"))
        out.append(f"| {on['pulse_index']} | {int(off['frame']) - int(on['frame'])} | {len(inside)} "
                   f"| {max((v for _, v in inside), default=0):.2f} | {last - stop:.3f} | {end - last:.3f} "
                   f"| {tail[-1] if tail else float('nan'):.3f} |")
    values = [value for _, value in residuals]
    out.append(f"\n재실행 {len(values)}회, 직후 오차 최대 {max(values, default=0):.3f} cm, 중앙 "
               f"{percentile(values, 0.5) if values else 0:.3f} cm")
    return out


def input_row(run_id: str) -> str:
    run_dir = RUNS / run_id
    played = rows(run_dir, "client_cli_input")
    sends = {row["frame"]: row for row in rows(run_dir, "client_cli_send") if row["move_type"] == "New"}
    max_accel = 1500.0  # 런타임 MaxAcceleration(s3_dev_0c 로그). 도구 검증용 값이다.
    max_angle, max_mag, joined = 0.0, 0.0, 0
    for row in played:
        send = sends.get(row["frame"])
        if not send:
            continue
        joined += 1
        rad = math.radians(float(row["yaw_deg"]))
        fwd, right = float(row["move_fwd"]), float(row["move_right"])
        want = (fwd * math.cos(rad) - right * math.sin(rad), fwd * math.sin(rad) + right * math.cos(rad))
        got = (float(send["accel_x"]), float(send["accel_y"]))
        want_size, got_size = math.hypot(*want), math.hypot(*got)
        max_mag = max(max_mag, abs(min(want_size, 1.0) * max_accel - got_size))
        if want_size and got_size:
            cos = (want[0] * got[0] + want[1] * got[1]) / (want_size * got_size)
            max_angle = max(max_angle, math.degrees(math.acos(max(-1.0, min(1.0, cos)))))
    indices = [int(row["row_index"]) for row in played]
    return (f"| {run_id} | {len(played)} | {joined} | {max_angle:.3f} | {max_mag:.2f} "
            f"| {sum(row['input_leak'] == '1' for row in played)} | {indices[-1] if indices else -1} "
            f"| {all(a <= b for a, b in zip(indices, indices[1:]))} |")


def start_row(run_id: str) -> str:
    run_dir = RUNS / run_id
    info = rows(run_dir, "host_run_info")[0]
    moves = in_frames(rows(run_dir, "host_srv_move"), trial_frames(run_dir, "host"))
    xs = [float(row["server_loc_after_x"]) for row in moves]
    ys = [float(row["server_loc_after_y"]) for row in moves]
    zs = [float(row["server_loc_after_z"]) for row in moves]
    return (f"| {run_id} | {info['pawn_loc_x']}, {info['pawn_loc_y']}, {info['pawn_loc_z']} | {max(xs) - min(xs):.1f} "
            f"| {max(ys) - min(ys):.1f} | {min(zs):.4f} | {max(zs):.4f} | {max(zs) - min(zs):.4f} |")


def residual_row(run_id: str) -> str:
    values = [value for _, value in replay_residuals(run_id)]
    return (f"| {run_id} | {len(values)} | {percentile(values, 0.5):.3f} | {percentile(values, 0.95):.3f} "
            f"| {max(values):.3f} | {values[-1]:.3f} |")


def important_row(run_id: str) -> str:
    """cli_send New마다 그때의 마지막 확인 이동과 가속 방향을 비교한다. important는 엔진 함수 값(cli_send 열)이다."""
    run_dir = RUNS / run_id
    frames = trial_frames(run_dir, "client")
    sends = [row for row in rows(run_dir, "client_cli_send") if row["move_type"] == "New"]
    accel = {row["ts"]: (float(row["accel_x"]), float(row["accel_y"])) for row in sends}
    answers = sorted((int(row["frame"]), row["target_ts"]) for row in rows(run_dir, "client_cli_resp"))
    over, total, cursor, acked = 0, 0, 0, None
    ages = []
    for row in sends:
        while cursor < len(answers) and answers[cursor][0] <= int(row["frame"]):
            acked = answers[cursor][1]
            cursor += 1
        if int(row["frame"]) not in frames or acked not in accel:
            continue
        now, old = accel[row["ts"]], accel[acked]
        now_size, old_size = math.hypot(*now), math.hypot(*old)
        total += 1
        over += bool(now_size and old_size and (now[0] * old[0] + now[1] * old[1]) / (now_size * old_size) < 0.9)
        ages.append(float(row["ts"]) - float(acked))
    in_trial = [row for row in sends if int(row["frame"]) in frames]
    important = sum(row["important"] == "1" for row in in_trial) / len(in_trial)
    return (f"| {run_id} | {total} | {over / total:.2%} | {important:.2%} | {percentile(ages, 0.5) * 1000:.0f} "
            f"| {min(ages) * 1000:.0f}~{max(ages) * 1000:.0f} |")


def record_row(record_run: str, play_run: str) -> str:
    """녹화 회차와 그 파일을 재생한 회차의 위치를 시행 시작 기준 같은 t에서 비교한다."""
    record_dir = RUNS / record_run
    frames = trial_frames(record_dir, "client")
    recorded = [(float(row["world_s"]), *vec(row, "saved_end_loc")) for row in rows(record_dir, "client_cli_send")
                if row["move_type"] == "New" and int(row["frame"]) in frames]
    played = track(play_run)
    first = recorded[0][0] - played[0][0]
    gaps, j = [], 0
    for t, *pos in played:
        t += first
        while j + 2 < len(recorded) and recorded[j + 1][0] < t:
            j += 1
        t0, t1 = recorded[j][0], recorded[j + 1][0]
        if t0 <= t <= t1:
            w = (t - t0) / (t1 - t0)
            gaps.append(math.dist(pos, [recorded[j][k] + w * (recorded[j + 1][k] - recorded[j][k]) for k in (1, 2, 3)]))
    return f"| {record_run} / {play_run} | {len(gaps)} | {max(gaps):.3f} | {sum(gaps) / len(gaps):.3f} |"


def run_row(run_id: str) -> str:
    """회차 상태와 시행 중 포그라운드. 클라이언트 창이 시행 내내 앞에 있지 않았으면 이탈로 표시한다."""
    manifest = json.loads((RUNS / run_id / "manifest.json").read_text(encoding="utf-8"))
    foreground = manifest.get("foreground") or {}
    samples, on_client = foreground.get("samples", 0), foreground.get("client_samples", 0)
    left = "없음" if samples and samples == on_client else "**이탈**"
    others = sorted({f"{name}({role})" for name, role in foreground.get("during", [])})
    return (f"| {run_id} | {manifest.get('kind')} | {manifest.get('result')} | {manifest['git']['commit'][:7]} "
            f"| {manifest['git']['dirty_files']} | {on_client}/{samples} | {left} | {', '.join(others)} |")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repro", nargs=2, metavar="RUN")
    parser.add_argument("--inject", nargs="*", default=[])
    parser.add_argument("--pulse", nargs="*", default=[])
    parser.add_argument("--input", nargs="*", default=[])
    parser.add_argument("--start", nargs="*", default=[])
    parser.add_argument("--runs", nargs="*", default=[])
    parser.add_argument("--residual", nargs="*", default=[])
    parser.add_argument("--important", nargs="*", default=[])
    parser.add_argument("--record", nargs=2, metavar="RUN")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.residual:
        print("| 회차 | 재실행 | 직후 오차 중앙(cm) | 95% | 최대 | 마지막 |\n|---|---|---|---|---|---|")
        print("\n".join(residual_row(run) for run in args.residual))
    if args.important:
        print("| 회차 | 이동 | 25.8° 초과 | IsImportantMove | 확인 이동 나이 중앙(ms) | 범위(ms) |\n|---|---|---|---|---|---|")
        print("\n".join(important_row(run) for run in args.important))
    if args.record:
        print("| 회차 | 표본 | 위치 차 최대(cm) | 평균 |\n|---|---|---|---|")
        print(record_row(*args.record))
    if args.runs:
        print("| 회차 | kind | 결과 | 커밋 | 더러운 파일 | 클라이언트가 앞(초 표본) | 이탈 | 시행 중 포그라운드 |")
        print("|---|---|---|---|---|---|---|---|")
        print("\n".join(run_row(run) for run in args.runs))
    if args.repro:
        print("| 회차 | 표본 | 위치 차 최대(cm) | 평균 | 95% | 보정 결정 | 보정 전송 |\n|---|---|---|---|---|---|---|")
        print(repro_row(*args.repro))
    if args.inject:
        print("| 회차 | 주입 행 | 적용 시점 불일치 | 첫 새 값까지 프레임 | 보정 결정 | 오차 최대(cm) | 95% | 큰 보정 | 전송 | 버림 | 평균 간격(초) | 클라이언트 속도 | 강제 진행 |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        print("\n".join(inject_row(run) for run in args.inject))
    for run in args.pulse:
        print(f"\n{run}\n")
        print("\n".join(pulse_report(run)))
    if args.input:
        print("| 회차 | cli_input 행 | cli_send 대조 | 방향 차 최대(°) | 크기 차 최대(cm/s²) | input_leak | 마지막 행 번호 | 행 번호 단조 |")
        print("|---|---|---|---|---|---|---|---|")
        print("\n".join(input_row(run) for run in args.input))
    if args.start:
        print("| 회차 | 시작 위치 | X 범위(cm) | Y 범위 | Z 최소 | Z 최대 | Z 폭 |\n|---|---|---|---|---|---|---|")
        print("\n".join(start_row(run) for run in args.start))
    return 0


if __name__ == "__main__":
    sys.exit(main())
