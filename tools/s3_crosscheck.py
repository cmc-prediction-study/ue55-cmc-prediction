"""S3 검증 표를 Markdown으로 낸다. 엔진 로그 대조, 같은 프레임 우회 판별, 판정 범위, 손실 대조."""
import argparse
import json
import math
import re
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path

from run_stats import CORRECTION_KINDS, RUNS, in_frames, rows, trial_frames

SERVER_LINE = re.compile(r"\*\*\* Server: Error for \S+ at Time=([\d.]+) is ([\d.]+) LocDiff")
CLIENT_LINE = re.compile(r"\*\*\* Client: Error for \S+ at Time=([\d.]+) is .* SavedMoves (\d+)")
REPLAY_LINE = re.compile(r"Replaying (\d+) Moves, starting at Timestamp ([\d.]+)")
EXPIRED_LINE = re.compile(r"ServerMove: TimeStamp expired: ([\d.]+), CurrentTimeStamp")
FORCED_LINE = re.compile(r"ForcePositionUpdate: \S+ \(DeltaTime [\d.]+ -> ServerTimeStamp ([\d.]+)\)")
END_MARGIN_S = 1.0  # 시행 끝에 오가는 중인 이동과 응답을 뺀다.


def stamp(text: str, digits: int) -> str:
    """CSV의 %.9g 값을 float로 되돌려 엔진 로그(%.3f, %f)와 같은 자리로 찍는다."""
    return f"{struct.unpack('f', struct.pack('f', float(text)))[0]:.{digits}f}"


def window(run_dir: Path) -> tuple[float, float]:
    """비교 구간. 양쪽 표와 로그를 같은 클라이언트 타임스탬프로 자른다."""
    frames = trial_frames(run_dir, "client")
    stamps = [float(row["ts"]) for row in rows(run_dir, "client_cli_send")
              if row["move_type"] == "New" and int(row["frame"]) in frames]
    return min(stamps), max(stamps) - END_MARGIN_S


def log_lines(run_dir: Path, role: str) -> list[str]:
    return (run_dir / f"{role}.log").read_text(encoding="utf-8-sig", errors="replace").splitlines()


def hits(lines: list[str], pattern: re.Pattern) -> list[re.Match]:
    return [match for line in lines if (match := pattern.search(line))]


def match_row(name: str, left: list, right: list) -> str:
    a, b = Counter(left), Counter(right)
    matched = sum((a & b).values())
    total = max(sum(a.values()), sum(b.values()))
    rate = f"{matched / total * 100:.1f}%" if total else "표본 없음"
    missing = sorted((a - b).elements(), key=str)[:3] + sorted((b - a).elements(), key=str)[:3]
    return f"| {name} | {sum(a.values())} | {sum(b.values())} | {matched} | {rate} | {missing or ''} |"


def engine_log_report(run_id: str) -> list[str]:
    run_dir = RUNS / run_id
    low, high = window(run_dir)
    inside = lambda value: low <= float(value) <= high
    judge = rows(run_dir, "host_srv_judge")
    send = rows(run_dir, "host_srv_send")
    move = rows(run_dir, "host_srv_move")
    force = rows(run_dir, "host_srv_force")
    adjust = rows(run_dir, "client_cli_adjust")
    replay = rows(run_dir, "client_cli_replay")
    response = rows(run_dir, "client_cli_resp")
    host_log, client_log = log_lines(run_dir, "host"), log_lines(run_dir, "client")
    # 표와 로그를 찍은 값으로 함께 자른다. 원값으로 자르면 경계에서 한쪽만 남는다.
    server = [m for m in hits(host_log, SERVER_LINE) if inside(m[1])]
    decided = [r for r in judge if r["result"] in CORRECTION_KINDS and inside(stamp(r["client_ts"], 3))]
    client = [m for m in hits(client_log, CLIENT_LINE) if inside(m[1])]
    found = [r for r in adjust if r["found"] == "1" and inside(stamp(r["target_ts"], 3))]
    log_replay = [m for m in hits(client_log, REPLAY_LINE) if inside(m[2])]
    table_replay = [r for r in replay if int(r["replay_count"]) > 0 and inside(stamp(r["first_ts"], 6))]
    expired = [m for m in hits(host_log, EXPIRED_LINE) if inside(m[1])]
    rejected = [r for r in move if r["result"] == "rejected" and inside(stamp(r["client_ts"], 6))]
    last_adjust = {r["batch_seq"]: r for r in adjust if r["found"] == "1"}
    teleport_ok = sum(all(r[f"before_loc_{axis}"] == last_adjust[r["batch_seq"]][f"after_loc_{axis}"] for axis in "xyz")
                      for r in table_replay if r["batch_seq"] in last_adjust)
    return [
        f"### {run_id} (타임스탬프 {low:.3f}~{high:.3f})", "",
        "| 대조 | 왼쪽 | 오른쪽 | 일치 | 일치율 | 어긋난 예 |", "|---|---|---|---|---|---|",
        match_row("서버 보정 경고 `Time` ↔ `srv_judge` 보정 결정", [m[1] for m in server],
                  [stamp(r["client_ts"], 3) for r in decided]),
        match_row("서버 보정 경고 오차 ↔ `srv_judge.loc_diff_cm`", [(m[1], m[2]) for m in server],
                  [(stamp(r["client_ts"], 3), f"{float(r['loc_diff_cm']):.3f}") for r in decided]),
        match_row("클라이언트 보정 경고 (`Time`, `SavedMoves`) ↔ `cli_adjust` found=1", [(m[1], m[2]) for m in client],
                  [(stamp(r["target_ts"], 3), r["saved_after"]) for r in found]),
        match_row("`srv_send` corr_sent ↔ `cli_adjust` (손실 0%)",
                  [r["pending_ts"] for r in send if r["result"] == "corr_sent" and inside(r["pending_ts"])],
                  [r["target_ts"] for r in adjust if inside(r["target_ts"])]),
        match_row("`srv_send` ack_sent ↔ `cli_resp` ack (손실 0%)",
                  [r["pending_ts"] for r in send if r["result"] == "ack_sent" and inside(r["pending_ts"])],
                  [r["target_ts"] for r in response if r["kind"] == "ack" and inside(r["target_ts"])]),
        match_row("`cli_resp` correction ↔ `cli_adjust`",
                  [r["target_ts"] for r in response if r["kind"] == "correction" and inside(r["target_ts"])],
                  [r["target_ts"] for r in adjust if inside(r["target_ts"])]),
        match_row("`Replaying` (N, 시작 ts) ↔ `cli_replay`", [(m[1], m[2]) for m in log_replay],
                  [(r["replay_count"], stamp(r["first_ts"], 6)) for r in table_replay]),
        match_row("`TimeStamp expired` ↔ `srv_move` rejected", [m[1] for m in expired], [stamp(r["client_ts"], 6) for r in rejected]),
        # 첫 이동 전의 강제 진행은 로그를 남기지 않는다(CMC.cpp:8519-8523).
        match_row("`ForcePositionUpdate` ↔ `srv_force`", [m[1] for m in hits(host_log, FORCED_LINE) if inside(m[1])],
                  [stamp(r["client_ts_after"], 2) for r in force
                   if r["server_move_occurred"] == "1" and inside(stamp(r["client_ts_after"], 2))]),
        "", f"재실행 전 위치 = 마지막 보정 뒤 위치: {teleport_ok}/{len(table_replay)}", "",
    ]


def bypass_row(run_id: str) -> str:
    """같은 프레임 우회 판별. 시행 구간만 본다. CMC.cpp:9950의 float, double 비교가 우회를 막는지 가른다."""
    run_dir = RUNS / run_id
    fps = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["args"]["host_fps"]
    judge = in_frames(rows(run_dir, "host_srv_judge"), trial_frames(run_dir, "host"))
    by_frame = defaultdict(list)
    for row in judge:
        by_frame[row["frame"]].append(row["result"])
    is_correction = lambda kind: kind in CORRECTION_KINDS
    skip = "skipped_delay_bounds"
    # 그 프레임에서 첫 보정 결정 뒤에 온 판정을 모두 본다.
    after_correction = [kind for results in by_frame.values()
                        for index, kind in enumerate(results) if any(map(is_correction, results[:index]))]
    corr_then_skip = sum(kind == skip for kind in after_correction)
    corr_then_other = len(after_correction) - corr_then_skip
    same_frame = [row for row in judge if row["overwrote"] == "1" and row["overwritten_same_frame"] == "1"]
    over_good = sum(row["overwritten_kind"] == "good" for row in same_frame)
    over_corr = sum(row["overwritten_kind"] in CORRECTION_KINDS for row in same_frame)
    skipped = [row for row in judge if row["result"] == skip]
    since = [abs(float(row["since_last_update_s"])) for row in skipped]
    return (f"| {run_id} | {fps} | {len(judge)} | {sum(len(r) >= 2 for r in by_frame.values())} | "
            f"{sum(is_correction(row['result']) for row in judge)} | {len(skipped)} | {corr_then_skip} | {corr_then_other} | "
            f"{len(same_frame)} | {over_good} | {over_corr} | "
            f"{sum(row['update_time_equal'] == '1' for row in judge)} | {max(since, default=0) * 1e3:.4f} |")


def bypass_report(run_ids: list[str]) -> list[str]:
    return ["| 회차 | 호스트 fps | 판정 | NewMove 2개 이상 프레임 | 보정 결정 | `skipped_delay_bounds` | 같은 프레임: 보정 뒤 건너뜀 | "
            "같은 프레임: 보정 뒤 판정됨 | 같은 프레임 덮어쓰기 | 정상을 덮음 | 보정을 덮음 | `update_time_equal`=1 | 건너뜀의 경과 최대(ms) |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
            *[bypass_row(run_id) for run_id in run_ids], ""]


def target_row(run_id: str) -> str:
    """NewMove가 2개 이상인 프레임에서 나간 보정의 대상이 그 프레임의 마지막 이동인가."""
    run_dir = RUNS / run_id
    frames = trial_frames(run_dir, "host")
    by_frame = defaultdict(list)
    for row in in_frames(rows(run_dir, "host_srv_judge"), frames):
        by_frame[row["frame"]].append(row["client_ts"])
    sent = [row for row in in_frames(rows(run_dir, "host_srv_send"), frames)
            if row["result"] == "corr_sent" and len(by_frame[row["frame"]]) >= 2]
    last = sum(row["pending_ts"] == by_frame[row["frame"]][-1] for row in sent)
    return f"| {run_id} | {len(sent)} | {last} | {len(sent) - last} |"


def target_report(run_ids: list[str]) -> list[str]:
    return ["| 회차 | NewMove 2개 이상 프레임에서 나간 보정 | 대상이 마지막 이동 | 대상이 앞선 이동 |",
            "|---|---|---|---|", *[target_row(run_id) for run_id in run_ids], ""]


def threshold_row(run_id: str) -> str:
    """전송 규칙 대조. since_adj_s와 threshold_s는 CMC.cpp:10814와 같은 식으로 만든 값이다."""
    send = in_frames(rows(RUNS / run_id, "host_srv_send"), trial_frames(RUNS / run_id, "host"))
    since = lambda row: float(row["since_adj_s"])
    limit = lambda row: float(row["threshold_s"])
    sent = [row for row in send if row["result"] == "corr_sent"]
    dropped = [row for row in send if row["result"] == "corr_dropped"]
    # 직전 corr_sent 뒤 몇 프레임째의 판정이 나갔는가. 프레임이 쌓이는 모양을 본다.
    last_sent, by_gap = None, Counter()
    for row in send:
        if row["result"] in ("corr_sent", "corr_dropped"):
            if last_sent is not None:
                by_gap[(int(row["frame"]) - last_sent, row["result"])] += 1
            if row["result"] == "corr_sent":
                last_sent = int(row["frame"])
    gaps = sorted({gap for gap, _ in by_gap})[:8]
    shape = ", ".join(f"{gap}: {by_gap[(gap, 'corr_sent')]}/{by_gap[(gap, 'corr_dropped')]}" for gap in gaps)
    return (f"| {run_id} | {dict(sorted(Counter(row['threshold_s'] for row in sent + dropped).items()))} | {len(sent)} | {len(dropped)} | "
            f"{sum(since(row) <= limit(row) for row in sent)} | {sum(since(row) > limit(row) for row in dropped)} | "
            f"{min((since(row) - limit(row) for row in sent), default=0) * 1e3:.3f} | {shape} |")


def threshold_report(run_ids: list[str]) -> list[str]:
    return ["| 회차 | 임계값(초): 행 수 | 보낸 보정 | 버린 보정 | 임계 이하인데 보냄 | 임계 초과인데 버림 | 보낸 보정의 초과분 최소(ms) | 직전 전송 뒤 프레임: 보냄/버림 |",
            "|---|---|---|---|---|---|---|---|", *[threshold_row(run_id) for run_id in run_ids], ""]


def scope_report(run_id: str) -> list[str]:
    """판정 안 함 확인. Old는 New로 판정된 뒤 다시 와서 거부될 수 있으므로 처리된 행만 본다."""
    run_dir = RUNS / run_id
    move = rows(run_dir, "host_srv_move")
    judge = rows(run_dir, "host_srv_judge")
    judged = {row["client_ts"] for row in judge}
    accepted_new = [row for row in move if row["move_type"] == "New" and row["result"] != "rejected"]
    leaked = [row for row in move if row["move_type"] in ("Pending", "Old") and row["result"] == "processed"
              and row["client_ts"] in judged]
    count = lambda kind: sum(r["move_type"] == kind and r["result"] == "processed" for r in move)
    merged = sum(int(row["merged_moves"]) > 1 for row in rows(run_dir, "client_cli_send"))
    return [
        f"### {run_id}: 판정 범위", "",
        f"- `srv_judge` 행 {len(judge)}, 받아들인 NewMove {len(accepted_new)}",
        f"- 처리된 Pending {count('Pending')}, Old {count('Old')}. 그중 판정 행이 있는 것 {len(leaked)} (0이어야 한다)",
        f"- `cli_send`에서 `merged_moves > 1`인 행 {merged}", "",
    ]


def loss_report(run_id: str) -> list[str]:
    run_dir = RUNS / run_id
    low, high = window(run_dir)
    expected = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["args"]["loss_pct"] / 100
    sent = [row for row in rows(run_dir, "client_cli_send") if low <= float(row["ts"]) <= high]
    arrived = defaultdict(list)
    for row in rows(run_dir, "host_srv_move"):
        arrived[row["client_ts"]].append(row)
    rpcs = [row for row in sent if row["move_type"] == "New"]
    lost = [row for row in rpcs if not any(a["move_type"] == "New" for a in arrived.get(row["ts"], []))]
    recovered = [row for row in lost if any(a["move_type"] == "Old" and a["result"] == "processed"
                                            for a in arrived.get(row["ts"], []))]
    vanished = [row for row in lost if row["ts"] not in arrived]
    too_late = [row for row in lost if row not in recovered and row not in vanished]
    important = [row for row in lost if row["important"] == "1"]
    old_sent = [row for row in sent if row["move_type"] == "Old"]
    old_arrived = [a for row in {r["ts"]: r for r in old_sent}.values() for a in arrived.get(row["ts"], [])
                   if a["move_type"] == "Old"]
    old_processed = {a["client_ts"] for a in old_arrived if a["result"] == "processed"}
    lost_stamps = {row["ts"] for row in lost}
    sigma = math.sqrt(expected * (1 - expected) / len(rpcs)) if expected else 0.0
    judge = [row for row in rows(run_dir, "host_srv_judge") if low <= float(row["client_ts"]) <= high]
    # Old가 처음 실린 RPC가 New의 RPC보다 몇 번째 뒤인가. CMC.cpp:8700-8701이 마지막 저장 이동을 빼므로 2부터여야 한다.
    new_seq = {row["ts"]: int(row["rpc_seq"]) for row in rpcs}
    first_old = {}
    for row in old_sent:
        first_old.setdefault(row["ts"], int(row["rpc_seq"]))
    distance = Counter(seq - new_seq[ts] for ts, seq in first_old.items() if ts in new_seq)
    lost_seq = {int(row["rpc_seq"]) for row in lost}
    next_lost = lambda row: int(row["rpc_seq"]) + 1 in lost_seq
    return [
        f"### {run_id}: 손실 대조", "",
        f"- 보낸 RPC {len(rpcs)}, New가 안 온 RPC {len(lost)} = {len(lost) / len(rpcs) * 100:.2f}% "
        f"(설정 {expected * 100:.0f}%, 95% 범위 {max(0, expected - 1.96 * sigma) * 100:.2f}~{(expected + 1.96 * sigma) * 100:.2f}%)",
        f"- 사라진 New {len(lost)}: Old로 처리돼 복구 {len(recovered)}, Old로 왔지만 늦어서 거부 {len(too_late)}, 어떤 역할로도 안 옴 {len(vanished)}",
        f"- 사라진 New 중 보낼 때 중요한 이동 {len(important)}, 그중 복구 {sum(row in recovered for row in important)}",
        f"- 보낸 Old 행 {len(old_sent)}. 서버에 온 Old 행 {len(old_arrived)}: "
        f"처리 {sum(a['result'] == 'processed' for a in old_arrived)}, 거부 {sum(a['result'] == 'rejected' for a in old_arrived)}",
        f"- 처리된 Old의 타임스탬프 중 New로는 안 온 것: {len(old_processed & lost_stamps)}/{len(old_processed)}",
        f"- Old가 처음 실린 RPC − New의 RPC: {dict(sorted(distance.items())[:6])}",
        f"- 바로 다음 RPC의 New도 사라진 경우: 복구 {sum(next_lost(row) for row in recovered)}/{len(recovered)}, "
        f"늦어서 거부 {sum(next_lost(row) for row in too_late)}/{len(too_late)}",
        f"- 이 구간의 판정: {dict(sorted(Counter(row['result'] for row in judge).items()))}", "",
    ]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs", nargs="*", default=[], help="엔진 로그 회차")
    parser.add_argument("--bypass", nargs="*", default=[], help="같은 프레임 우회를 판별할 회차")
    parser.add_argument("--thresholds", nargs="*", default=[], help="전송 규칙을 대조할 회차")
    parser.add_argument("--scope", nargs="*", default=[], help="판정 범위를 볼 회차")
    parser.add_argument("--loss", nargs="*", default=[], help="손실 대조 회차")
    parser.add_argument("--out", type=Path, help="없으면 표준 출력")
    args = parser.parse_args()
    lines = ["# S3 교차 확인", "", "## 엔진 로그 대조", ""]
    for run_id in args.logs:
        lines += engine_log_report(run_id)
    if args.bypass:
        lines += ["## 같은 프레임 우회 판별", ""] + bypass_report(args.bypass)
        lines += ["## 나간 보정의 대상", ""] + target_report(args.bypass)
    if args.thresholds:
        lines += ["## 전송 임계값", ""] + threshold_report(args.thresholds)
    lines += ["## 판정 범위", ""]
    for run_id in args.scope:
        lines += scope_report(run_id)
    lines += ["## 손실 대조", ""]
    for run_id in args.loss:
        lines += loss_report(run_id)
    text = "\n".join(lines)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
