"""S11 손 계산 대조. 미리 정한 회차마다 docs/criteria.yaml의 정의 문장을 그대로 따라 원자료에서 다시 계산하고,
analyze.py 결과(per_run.csv, pulses.csv, judgment.csv)와 맞춘다. 분석 코드(analysis/)와 pandas를 쓰지 않는다. 원자료는 읽기만 한다.
.venv/Scripts/python tools/s11_handcheck.py --main results/main [--root Runs] → <main>/handcheck.md. 하나라도 다르면 1로 끝난다."""
import argparse
import csv
import json
import math
import statistics
import sys
from fractions import Fraction
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CORRECTIONS = ("correction_decided", "forced", "force_client_update")
KIND_NAMES = {"correction_decided": "decided", "forced": "forced", "force_client_update": "force_update"}
SKIP = "skipped_delay_bounds"
MOVE_ORDER = ("New", "Pending", "Old")
# S11 계획 4.5절. 결과를 보기 전에 정했다(각 조건의 r1).
PICK = {"rtt": "main_B_rtt200_r1", "H1": "main_A_mlow_a005_r1", "H2": "main_B_rtt200_r1", "H3_1": "main_C_l5_straight_r1",
        "H3": "main_C_l5_irregular_r1", "H4_gap": "main_D_h45_rtt100_r1", "H4_trip": "main_D_h30_rtt100_r1",
        "E_base": "main_E_baseline_rtt100_r1", "E_cmc": "main_E_character_rtt100_r1"}
REGISTERED = {"H4-1a": (60, (6, 7, 8)), "H4-1b": (45, (5, 6)), "H4-1c": (30, (3, 4))}


class Raw:
    """회차 폴더의 CSV를 문자열 그대로 읽는다."""

    def __init__(self, root: Path, run_id: str):
        self.dir, self.id = root / run_id, run_id

    def rows(self, name: str) -> list[dict]:
        path = self.dir / f"{name}.csv"
        if not path.exists():
            return []
        with open(path, encoding="utf-8", newline="") as file:
            return list(csv.DictReader(file))

    def trial_frames(self, role: str) -> set[str]:
        return {row["frame"] for row in self.rows(f"{role}_frame") if row["trial_phase"] == "trial"}

    def trial(self, name: str) -> list[dict]:
        frames = self.trial_frames(name.split("_")[0])
        return [row for row in self.rows(name) if row["frame"] in frames]

    def info(self) -> dict:
        return self.rows("host_run_info")[0]


def rtt_ms(raw: Raw) -> float:
    """클라이언트 ExactPing의 시행 구간 중앙값(docs/criteria.yaml:25)."""
    return statistics.median(float(r["exact_ping_ms"]) for r in raw.rows("client_net") if r["trial_phase"] == "trial")


def h1(raw: Raw) -> dict:
    """H1 지표(docs/criteria.yaml:26-32). 판정 행은 파일 순서가 처리 순서다."""
    judge, send = raw.trial("host_srv_judge"), raw.trial("host_srv_send")
    decided = [r for r in judge if r["result"] == "correction_decided"]
    same_mode = [r for r in decided if r["mode_mismatch"] == "0"]
    good = [r for r in judge if r["result"] == "good"]
    sent = [r for r in send if r["result"] == "corr_sent"]
    by_frame = {}
    for r in judge:
        by_frame.setdefault(r["frame"], []).append(r["result"])
    after = [kind for kinds in by_frame.values() for i, kind in enumerate(kinds) if any(k in CORRECTIONS for k in kinds[:i])]
    out = {"below_mpes_corrections": sum(float(r["loc_diff_sq"]) <= float(r["mpes_cm2"]) for r in same_mode),
           "good_above_mpes": sum(float(r["loc_diff_sq"]) > float(r["mpes_cm2"]) for r in good),
           "gap_le_threshold": sum(float(r["since_adj_s"]) <= float(r["threshold_s"]) for r in sent),
           "corr_dropped": sum(r["result"] == "corr_dropped" for r in send),
           "corr_large": sum(r["result"] in ("corr_sent", "corr_dropped") and r["large_correction"] == "1" for r in send),
           "corr_decided": len(decided), "corr_forced": sum(r["result"] == "forced" for r in judge),
           "corr_force_update": sum(r["result"] == "force_client_update" for r in judge),
           "skipped_after_correction": sum(k == SKIP for k in after), "judged_after_correction": sum(k != SKIP for k in after)}
    for name in KIND_NAMES.values():  # 그 프레임의 첫 보정 종류별(S11 승인 3)
        out[f"skipped_after_{name}"] = out[f"judged_after_{name}"] = 0
    for kinds in by_frame.values():
        first = next((i for i, k in enumerate(kinds) if k in CORRECTIONS), None)
        if first is not None:
            for k in kinds[first + 1:]:
                out[f"{'skipped' if k == SKIP else 'judged'}_after_{KIND_NAMES[kinds[first]]}"] += 1
    out |= {"_decided_min_cm": min((float(r["loc_diff_cm"]) for r in same_mode), default=math.nan),
            "_good_max_cm": max((float(r["loc_diff_cm"]) for r in good), default=math.nan), "_mpes_cm": float(judge[0]["mpes_cm2"]) ** 0.5}
    return out


def h2(raw: Raw, rtt: float) -> tuple[float, list[dict]]:
    """replay_mean_all과 묶음별 끝 보정의 재실행 직후 오차(docs/criteria.yaml:33-34)."""
    replays = raw.trial("client_cli_replay")
    mean_all = statistics.mean(int(r["replay_count"]) for r in replays)
    gap = rtt / 1000 + 2 * float(raw.info()["adj_interval_s"])
    sent = [r for r in raw.trial("host_srv_send") if r["result"] == "corr_sent"]
    groups = []
    for r in sent:
        if groups and float(r["qpc_s"]) - float(groups[-1][-1]["qpc_s"]) <= gap:
            groups[-1].append(r)
        else:
            groups.append([r])
    first = {}
    for r in replays:
        first.setdefault(r["target_ts"], r)
    processed = {}
    for r in raw.rows("host_srv_move"):
        if r["result"] == "processed":
            processed.setdefault(r["client_ts"], []).append(r)
    out = []
    for number, group in enumerate(groups, 1):
        stamp = group[-1]["pending_ts"]
        replay, error, server = first.get(stamp), math.nan, None
        if replay is not None and int(replay["replay_count"]) > 0:
            candidates = sorted(processed.get(replay["last_ts"], []), key=lambda m: MOVE_ORDER.index(m["move_type"]))
            if candidates:
                server = candidates[0]
                error = math.dist([float(replay[f"after_loc_{a}"]) for a in "xyz"], [float(server[f"server_loc_after_{a}"]) for a in "xyz"])
        out.append({"episode": number, "corrections": len(group), "pending_ts": stamp, "replay_count": int(replay["replay_count"]) if replay else -1,
                    "post_error_cm": error, "after": [replay[f"after_loc_{a}"] for a in "xyz"] if replay else None,
                    "server": [server[f"server_loc_after_{a}"] for a in "xyz"] if server else None})
    return mean_all, out


def h3(raw: Raw) -> dict:
    """손실 사건, 6 RPC 연결, 속도 변화(docs/criteria.yaml:35-38)."""
    frames, sends = raw.trial_frames("client"), raw.rows("client_cli_send")
    stamps = [float(r["ts"]) for r in sends if r["move_type"] == "New" and r["frame"] in frames]
    low, high = min(stamps), max(stamps) - 1.0  # 시행 구간, 끝 1초 여유(S11 해석 3)
    rpcs = [r for r in sends if r["move_type"] == "New" and low <= float(r["ts"]) <= high]
    arrived = {r["client_ts"] for r in raw.rows("host_srv_move") if r["move_type"] == "New"}
    lost = [r["ts"] not in arrived for r in rpcs]
    events, i = [], 0
    while i < len(rpcs):
        if not lost[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(rpcs) and lost[j + 1]:
            j += 1
        events.append((i, j))
        i = j + 1
    heads, previous = [], False
    for r in raw.rows("host_srv_judge"):
        if not low <= float(r["client_ts"]) <= high or r["result"] == SKIP:
            continue
        correction = r["result"] in CORRECTIONS
        if correction and not previous:
            heads.append(r["client_ts"])
        previous = correction
    position = {r["ts"]: k for k, r in enumerate(rpcs)}
    linked = set()
    for stamp in heads:
        k = position.get(stamp)
        earlier = [e for e, (_, end) in enumerate(events) if k is not None and end < k]
        if earlier and k - events[earlier[-1]][1] <= 6:
            linked.add(earlier[-1])
    pose = raw.rows("client_cli_pose")
    step = {a["frame"]: math.hypot(float(b["vel_x"]) - float(a["vel_x"]), float(b["vel_y"]) - float(a["vel_y"])) for a, b in zip(pose, pose[1:])}
    trial_steps = [value for frame, value in step.items() if frame in frames]
    return {"loss_events": len(events), "loss_linked_wide": len(linked),
            "loss_linked_wide_changing": sum(step.get(rpcs[events[e][0]]["frame"], 0.0) > 1.0 for e in linked),
            "speed_frames": len(trial_steps), "speed_frames_changing": sum(value > 1.0 for value in trial_steps)}


def h4_gaps(raw: Raw) -> dict[int, int]:
    sent = [int(r["frame"]) for r in raw.trial("host_srv_send") if r["result"] == "corr_sent"]
    out = {}
    for a, b in zip(sent, sent[1:]):
        out[b - a] = out.get(b - a, 0) + 1
    return out


def h4_trip(raw: Raw, rtt: float) -> dict:
    """이동 송신(같은 ts의 첫 cli_send) → 그 보정 수신(첫 cli_adjust), qpc_s(docs/criteria.yaml:41)."""
    first_send, first_recv = {}, {}
    for r in raw.rows("client_cli_send"):
        first_send.setdefault(r["ts"], r)
    for r in raw.rows("client_cli_adjust"):
        first_recv.setdefault(r["target_ts"], r)
    values, not_new = [], 0
    for r in raw.trial("host_srv_send"):
        sent, received = first_send.get(r["pending_ts"]), first_recv.get(r["pending_ts"])
        if r["result"] != "corr_sent" or sent is None or received is None:
            continue
        not_new += sent["move_type"] != "New"
        values.append((float(received["qpc_s"]) - float(sent["qpc_s"])) * 1000)
    mean = statistics.mean(values)
    return {"trip_pairs": len(values), "trip_mean_ms": mean, "trip_excess_ms": mean - rtt, "_first_send_not_new": not_new, "_first5": values[:5]}


def reaction(raw: Raw, threshold: float = 1.0) -> dict:
    """입력 시작 → 화면 위치(cli_pose)가 XY로 threshold cm 넘게 움직인 첫 프레임, 중앙값(docs/criteria.yaml:42)."""
    frames, onsets, before = raw.trial_frames("client"), [], False
    for r in raw.rows("client_cli_input"):
        active = abs(float(r["move_fwd"])) + abs(float(r["move_right"])) > 0
        if active and not before and r["frame"] in frames:
            onsets.append(float(r["qpc_s"]))
        before = active
    pose = [(float(r["qpc_s"]), float(r["loc_x"]), float(r["loc_y"])) for r in raw.rows("client_cli_pose")]

    def first_at(t: float) -> int:
        return next((i for i, p in enumerate(pose) if p[0] >= t), len(pose))

    values = []
    for k, start in enumerate(onsets):
        first = first_at(start)
        base, limit = pose[max(first - 1, 0)], first_at(onsets[k + 1]) if k + 1 < len(onsets) else len(pose)
        hit = next((i for i in range(first, limit) if math.hypot(pose[i][1] - base[1], pose[i][2] - base[2]) > threshold), None)
        values.append((pose[hit][0] - start) * 1000 if hit is not None else math.nan)
    return {"reaction_onsets": len(onsets), "reaction_ms": statistics.median(v for v in values if not math.isnan(v)), "_values_ms": values}


def r_squared(x: list[float], y: list[float]) -> float:
    mx, my = sum(x) / len(x), sum(y) / len(y)
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    return sxy * sxy / (sum((a - mx) ** 2 for a in x) * sum((b - my) ** 2 for b in y))


def fisher_greater(a: int, b: int, c: int, d: int) -> float:
    """[[a, b], [c, d]]의 Fisher 단측(큼) p = 왼쪽 위 칸이 a 이상일 초기하 확률."""
    row1, row2, col1 = a + b, c + d, a + c
    tail = sum(math.comb(row1, x) * math.comb(row2, col1 - x) for x in range(a, min(row1, col1) + 1))
    return float(Fraction(tail, math.comb(row1 + row2, col1)))


def num(row: dict, column: str) -> float:
    text = row.get(column, "")
    return float(text) if text not in ("", None) else math.nan


def aggregate(per_run: list[dict]) -> dict[str, float]:
    """20항목을 per_run.csv에서 따로 모은다(criteria.py를 쓰지 않는다)."""
    rows = [r for r in per_run if r["kind"] == "measure"]

    def pick(block: str | None = None, **equal) -> list[dict]:
        return [r for r in rows if (block is None or block in (r["block"] or "").split(","))
                and all(r[k] == v if isinstance(v, str) else (r[k] != "" and float(r[k]) == v) for k, v in equal.items())]

    def total(part: list[dict], column: str) -> float:
        return sum(v for v in (num(r, column) for r in part) if not math.isnan(v))

    def hist(part: list[dict]) -> dict[int, int]:
        out = {}
        for r in part:
            for key, value in json.loads(r["gap_frames_hist"] or "{}").items():
                out[int(key)] = out.get(int(key), 0) + value
        return out

    def mean(part: list[dict], column: str) -> float:
        values = [v for v in (num(r, column) for r in part) if not math.isnan(v)]
        return sum(values) / len(values)

    out = {"H1-1a": total(rows, "below_mpes_corrections"), "H1-1b": total(rows, "good_above_mpes")}
    large = {r["condition_id"] for r in rows if num(r, "corr_large") > 0}
    out["H1-2"] = total([r for r in rows if r["condition_id"] not in large], "gap_le_threshold")
    dropped = {}
    for r in pick("A"):
        if not math.isnan(num(r, "corr_dropped")):
            dropped[r["condition_id"]] = dropped.get(r["condition_id"], 0) + num(r, "corr_dropped")
    out["H1-3"] = min(dropped.values())
    skipped, judged = total(rows, "skipped_after_correction"), total(rows, "judged_after_correction")
    out["H1-4"] = skipped / (skipped + judged)
    pulse = pick("B", inject_mode="Pulse")
    fit = [r for r in pulse if not math.isnan(num(r, "replay_mean_all"))]
    out["H2-1"] = r_squared([num(r, "rtt_ms") for r in fit], [num(r, "replay_mean_all") for r in fit])
    out["H2-2"] = max(v for v in (num(r, "post_error_last_cm_max") for r in pulse) if not math.isnan(v))
    out["H3-1"] = total(pick("C", input_file="straight", set_loss_pct=5), "corr_decided")
    straight, rotate, irregular = (pick("C", input_file=name, set_loss_pct=5) for name in ("straight", "rotate_240", "irregular_s1"))

    def link(part: list[dict]) -> float:
        return total(part, "loss_linked_wide") / total(part, "loss_events")

    out["H3-2a"], out["H3-2b"] = link(rotate) - link(straight), link(irregular) - link(straight)
    a, linked = int(total(irregular, "loss_linked_wide_changing")), int(total(irregular, "loss_linked_wide"))
    changing, frames = int(total(irregular, "speed_frames_changing")), int(total(irregular, "speed_frames"))
    out["H3-3a"] = a / linked - changing / frames
    out["H3-3b"] = fisher_greater(a, linked - a, changing - a, frames - changing - (linked - a))
    for key, (fps, wanted) in REGISTERED.items():
        counts = hist(pick("D", set_host_fps=fps))
        out[key] = sum(counts.get(f, 0) for f in wanted) / sum(counts.values())
    out["H4-2"] = sum(v for k, v in hist(pick("D", set_host_fps=45)).items() if k < 5)

    def trip(fps: int, rtt: int) -> float:
        return mean(pick("D", set_host_fps=fps, set_rtt_ms=rtt), "trip_excess_ms")

    out["H4-3a"], out["H4-3b"] = trip(45, 100) - trip(60, 100), trip(30, 100) - trip(45, 100)
    out["H4-3c"], out["H4-3d"] = trip(45, 200) - trip(60, 200), trip(30, 200) - trip(45, 200)
    return out


def same(hand, analysis) -> bool:
    """문자열(간격 분포 JSON)은 그대로, 정수는 정확히, 실수는 상대·절대 1e-9 안. CSV의 빈 칸은 NaN이다."""
    if isinstance(hand, str):
        return hand == str(analysis)
    value = math.nan if analysis in ("", None) else float(analysis)
    if isinstance(hand, int) and not isinstance(hand, bool):
        return value == hand
    return (math.isnan(hand) and math.isnan(value)) or math.isclose(hand, value, rel_tol=1e-9, abs_tol=1e-9)


def read(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, default=REPO / "results" / "main")
    parser.add_argument("--root", type=Path, default=REPO / "Runs")
    parser.add_argument("--prefix", default="main", help="회차 접두어. S12 main2는 main2(미리 정한 조건의 r1은 그대로)")
    args = parser.parse_args()
    pick = {key: f"{args.prefix}_{value.split('_', 1)[1]}" for key, value in PICK.items()}
    per_run = read(args.main / "per_run.csv")
    by_id = {r["run_id"]: r for r in per_run}
    pulses = read(args.main / "pulses.csv")
    judged = {r["id"]: r for r in read(args.main / "judgment.csv")}
    checks, notes = [], []

    def check(label: str, run_id: str, hand, column: str | None = None, analysis=None):
        value = by_id[run_id][column] if column else analysis
        checks.append([label, f"`{run_id}`" if run_id else "전 회차", hand, value, "같음" if same(hand, value) else "**다름**"])

    raw = Raw(args.root, pick["rtt"])
    check("실측 왕복 `rtt_ms`", raw.id, rtt_ms(raw), "rtt_ms")
    raw = Raw(args.root, pick["H1"])
    values = h1(raw)
    for column, value in values.items():
        if not column.startswith("_"):
            check(f"H1 `{column}`", raw.id, value, column)
    notes.append(f"- `{raw.id}` 경계: 모드가 같은 보정 결정의 오차 최소 {values['_decided_min_cm']:.3f} cm, 정상 판정의 오차 최대 {values['_good_max_cm']:.3f} cm, "
                 f"허용 기준의 제곱근 {values['_mpes_cm']:.3f} cm")
    raw = Raw(args.root, pick["H2"])
    mean_all, episodes = h2(raw, rtt_ms(raw))
    check("H2-1 y `replay_mean_all`", raw.id, mean_all, "replay_mean_all")
    mine = [r for r in pulses if r["run_id"] == raw.id]
    check("H2-2 묶음 수", raw.id, len(episodes), analysis=len(mine))
    for episode, row in zip(episodes, mine):
        check(f"H2-2 묶음 {episode['episode']} 오차(cm)", raw.id, episode["post_error_cm"], analysis=row["post_error_cm"])
    valid = [e["post_error_cm"] for e in episodes if not math.isnan(e["post_error_cm"])]
    check("H2-2 `post_error_last_cm_max`", raw.id, max(valid) if valid else math.nan, "post_error_last_cm_max")
    check("H2-2 `post_error_last_missing`", raw.id, sum(math.isnan(e["post_error_cm"]) for e in episodes), "post_error_last_missing")
    notes.append(f"- `{raw.id}` 묶음 끝 보정(손으로 다시 볼 행): " + "; ".join(
        f"{e['episode']}: 보정 {e['corrections']}개, 대상 {e['pending_ts']}, 재실행 {e['replay_count']}개, 재실행 뒤 위치 {e['after']}, 같은 client_ts 서버 처리 뒤 위치 {e['server']}, "
        f"거리 {e['post_error_cm']:.4f} cm" for e in episodes))
    raw = Raw(args.root, pick["H3_1"])
    check("H3-1 `corr_decided`", raw.id, h1(raw)["corr_decided"], "corr_decided")
    raw = Raw(args.root, pick["H3"])
    for column, value in h3(raw).items():
        check(f"H3 `{column}`", raw.id, value, column)
    raw = Raw(args.root, pick["H4_gap"])
    analysis_hist = {int(k): v for k, v in json.loads(by_id[raw.id]["gap_frames_hist"]).items()}
    check("H4-1 간격 분포(프레임: 개수)", raw.id, json.dumps(dict(sorted(h4_gaps(raw).items()))), analysis=json.dumps(dict(sorted(analysis_hist.items()))))
    raw = Raw(args.root, pick["H4_trip"])
    trip = h4_trip(raw, rtt_ms(raw))
    for column in ("trip_pairs", "trip_mean_ms", "trip_excess_ms"):
        check(f"H4-3 `{column}`", raw.id, trip[column], column)
    notes.append(f"- `{raw.id}` 첫 송신 행이 New가 아닌 보정 {trip['_first_send_not_new']}개. 앞 5쌍의 이동 송신→보정 수신(ms, 왕복 경로): "
                 + ", ".join(f"{v:.2f}" for v in trip["_first5"]))
    for key in ("E_base", "E_cmc"):
        raw = Raw(args.root, pick[key])
        value = reaction(raw)
        check("E `reaction_onsets`", raw.id, value["reaction_onsets"], "reaction_onsets")
        check("E `reaction_ms`(중앙값)", raw.id, value["reaction_ms"], "reaction_ms")
        notes.append(f"- `{raw.id}` 입력 시작마다 반응 지연(ms): " + ", ".join(f"{v:.1f}" for v in value["_values_ms"]))
    for key, value in aggregate(per_run).items():
        check(f"판정 {key}", "", value, analysis=judged[key]["value"])
    bad = [row for row in checks if row[-1] != "같음"]

    def cell(value) -> str:
        return f"{value:.6g}" if isinstance(value, float) else str(value)

    lines = ["# 손 계산 대조", "", "정의 문장(`docs/criteria.yaml` metrics)을 그대로 따른 독립 계산(`csv`·`math`·`statistics`·`fractions`만)과 `analyze.py` 결과. "
             f"회차는 S11 계획 4.5절에서 미리 정했다. 정수는 같아야 하고 실수는 상대·절대 1e-9 안이다. 대조 {len(checks)}개, 다른 것 {len(bad)}개.", "",
             "| 대조 | 회차 | 손 계산 | 분석 | 결과 |", "|---|---|---|---|---|",
             *[f"| {label} | {run} | {cell(hand)} | {value} | {verdict} |" for label, run, hand, value, verdict in checks], "", "## 손으로 다시 볼 수 있는 값", "", *notes, ""]
    (args.main / "handcheck.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"대조 {len(checks)}개, 다른 것 {len(bad)}개 → {args.main / 'handcheck.md'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
