"""S8 결정 자료의 표. analyze.py 뒤에 돌린다. results/prelim/decision_tables.md를 쓰고 validation.md 끝에 도구 검증 보완을 붙인다.
원자료는 읽기만 한다. .venv/Scripts/python tools/s8_tables.py [--out results/prelim] [--prefix pre]"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

from analysis import common, h2, h3, h4, load, reuse  # noqa: E402

MARK = "<!-- s8_tables -->"
CLUSTER_GAP_MS = 8.0  # 같은 설정 왕복에서 낮은 무리 대표값보다 이만큼 크면 높은 무리로 표시한다(1프레임의 약 절반)
ANGLES = (1.0, 5.0, 25.84)


def table(head: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
            *["| " + " | ".join(text(cell) for cell in row) + " |" for row in rows], ""]


def text(value) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    if isinstance(value, (float, np.floating)):
        return f"{value:.2f}"
    return str(value)


def run_of(name: str) -> load.Run:
    return load.Run(reuse.run_stats.RUNS / name)


def cluster_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """호스트·클라이언트 60 fps 회차의 왕복과 프레임 위상. 무리는 설정 왕복별 최솟값 기준으로 나눈다."""
    data = frame[(frame["set_host_fps"] == 60) & (frame["set_client_fps"] == 60)].copy()
    phases = pd.DataFrame([common.phase(run_of(name)) for name in data["run_id"]], index=data.index)
    data[phases.columns] = phases
    data["rtt_p05"]= [run_of(name).trial("client_net")["exact_ping_ms"].quantile(.05) for name in data["run_id"]]
    data["rtt_p95"] = [run_of(name).trial("client_net")["exact_ping_ms"].quantile(.95) for name in data["run_id"]]
    data["low_rtt"] = data.groupby("set_rtt_ms")["rtt_ms"].transform("min")
    data["high"] = data["rtt_ms"] - data["low_rtt"] > CLUSTER_GAP_MS
    data["mixed"] = (data["rtt_p95"] - data["rtt_p05"] > CLUSTER_GAP_MS) | (data["phase_conc"] < 0.8)
    return data


def run_check(frame: pd.DataFrame) -> list[str]:
    """실행 점검. 진행 CSV와 manifest의 값이다."""
    progress = pd.read_csv(reuse.run_stats.RUNS / "pre_progress.csv")
    dlls, commits, dirty, grabs, taken, lines, others = set(), set(), 0, 0, 0, 0, []
    for name in frame["run_id"]:
        run = run_of(name)
        manifest = run.manifest
        dlls.add(manifest["project_dll"]["sha256"][:16])
        commits.add(manifest["git"]["commit"][:7])
        dirty += bool(manifest["git"]["dirty"])
        grab = manifest.get("foreground_grab") or {}
        grabs += grab.get("ok") is True
        taken += bool(grab.get("taken_back"))
        foreground = manifest["foreground"]
        if foreground["client_game_samples"] != foreground["samples"]:
            others.append(f"{name} {foreground['client_game_samples']}/{foreground['samples']}, 앞에 온 프로세스 " + ", ".join(item for item, role in foreground["during"] if role != "client"))
        if not manifest["args"].get("engine_logs"):
            lines += sum(len(reuse.run_stats.log_lines_in_trial(run.dir, role)) for role in ("host", "client"))
    host, client = frame["host_fps"] / frame["set_host_fps"], frame["client_fps"] / frame["set_client_fps"]
    out = ["## 실행 점검", "", "| 항목 | 값 |", "|---|---|",
           f"| 성공 / 전체 | {int((progress['result'] == 'ok').sum())} / {len(progress)} |", f"| 다시 돈 시도 | {int((progress['attempt'] > 1).sum())} |",
           f"| DLL sha256 앞 16자 | {', '.join(sorted(dlls))} |", f"| 커밋 | {', '.join(sorted(commits))}, 더러운 회차 {dirty} |",
           f"| `foreground_grab.ok` | {grabs} / {len(frame)}, 되찾은 회차 {taken} |", f"| 게임 창이 앞이 아닌 회차 | {'; '.join(others) or '없음'} |",
           f"| 엔진 로그를 끈 회차의 시행 중 로그 줄(양쪽 합) | {lines} |",
           f"| 설정 대비 평균 fps | 호스트 {host.min():.4f}~{host.max():.4f}, 클라이언트 {client.min():.4f}~{client.max():.4f} |",
           f"| 25 ms 초과 프레임(호스트 60 fps 회차) | 호스트 {int(frame.loc[frame['set_host_fps'] == 60, 'host_over_25ms'].sum())}, 클라이언트 {int(frame['client_over_25ms'].sum())} |", ""]
    return out


def validation_extra(frame: pd.DataFrame, clusters: pd.DataFrame) -> list[str]:
    lines = [MARK, "", *run_check(frame), "## 왕복 두 무리와 프레임 위상", "",
             "호스트·클라이언트 60 fps 회차. 왕복은 클라이언트 `ExactPing` 시행 구간 값이다. 위상 = 클라이언트 프레임 `qpc_s` − 직전 호스트 프레임 `qpc_s`의 원형 평균(주기 16.67 ms), 0 거리 = 위상에서 0 또는 16.67까지. 집중도 1이면 시행 내내 위상이 같다. 높음 = 설정 왕복별 최저보다 8 ms 넘게 큼. 섞임 = 시행 안의 5~95% 폭이 8 ms 넘거나 집중도 < 0.8.", ""]
    rows = []
    for row in clusters.sort_values(["set_rtt_ms", "rtt_ms"]).to_dict("records"):
        rows.append([row["run_id"], f"{row['set_rtt_ms']:g}", f"{row['rtt_ms']:.1f}", f"{row['rtt_p05']:.1f}~{row['rtt_p95']:.1f}", f"{row['host_rtt_ms']:.1f}",
                     f"{row['phase_ms']:.1f}", f"{row['phase_to_zero_ms']:.1f}", f"{row['phase_conc']:.2f}", "높음" if row["high"] else "낮음", "섞임" if row["mixed"] else ""])
    lines += table(["회차", "설정 왕복(ms)", "실측 왕복 중앙(ms)", "5~95%(ms)", "호스트 왕복(ms)", "위상(ms)", "0 거리(ms)", "집중도", "무리", "시행 안"], rows)
    clean = clusters[~clusters["mixed"]]
    rows = [[f"{level:g}", len(part), int(part["high"].sum()), text(part.loc[~part["high"], "rtt_ms"].median()), text(part.loc[part["high"], "rtt_ms"].median()),
             text(part.loc[part["high"], "rtt_ms"].median() - part.loc[~part["high"], "rtt_ms"].median())] for level, part in clusters.groupby("set_rtt_ms")]
    lines += ["### 설정 왕복별 무리", ""] + table(["설정 왕복(ms)", "회차", "높음", "낮음 중앙(ms)", "높음 중앙(ms)", "차(ms)"], rows)
    high, low = clean[clean["high"]], clean[~clean["high"]]
    lines += [f"섞이지 않은 {len(clean)}회차: 높음 {len(high)}회차의 0 거리 최대 {high['phase_to_zero_ms'].max():.2f} ms, 낮음 {len(low)}회차의 0 거리 최소 {low['phase_to_zero_ms'].min():.2f} ms.", ""]
    load_runs = frame[frame["group"] == "load"]
    rows = [[row["run_id"], "끔" if not row["instrument"] else ("켬+로그" if row["engine_logs"] else "켬"), f"{row['rtt_ms']:.1f}",
             row["host_frame_median_ms"], row["host_frame_p95_ms"], row["host_frame_max_ms"], int(row["host_over_25ms"]),
             row["client_frame_median_ms"], row["client_frame_p95_ms"], row["client_frame_max_ms"], int(row["client_over_25ms"])] for row in load_runs.to_dict("records")]
    lines += ["## 계측 끔/켬/켬+로그 프레임 시간", "", "왕복 100 ms 설정, 유지형 −30 cm/s, 호스트·클라이언트 60 fps, 30초. 회차 1개씩이다.", ""]
    lines += table(["회차", "계측", "실측 왕복(ms)", "호스트 중앙", "95%", "최대", "25 ms 초과", "클라이언트 중앙", "95%", "최대", "25 ms 초과"], rows)
    instrumented = frame[frame["align_offset_spread_ms"].notna()]
    lines += ["## 시각 정렬 요약", "", f"{len(instrumented)}회차. `qpc−world` 폭 최대 {instrumented['align_offset_spread_ms'].max():.2f} ms, 호스트 사건 오차 최대 {instrumented['align_host_event_error_ms'].max():.2f} ms, "
              f"범위 밖 클라이언트 행 합계 {int(instrumented['align_client_out_of_range'].sum())}, `qpc_s` 단조 증가 아님 {int((~instrumented['align_qpc_increasing'].astype(bool)).sum())}회차, "
              f"도착 지연 차이 최대 {frame['arrival_aligned_diff_max_ms'].max():.2f} ms.", ""]
    return lines


def injection_section(frame: pd.DataFrame) -> list[str]:
    """보정 1회 오차는 |Δ|에 비례한다. 비례 계수로 다른 크기를 추정한다."""
    runs = frame[frame["group"].isin(("A_inj", "A", "B", "D", "R")) & frame["corr_sent"].notna()].copy()
    runs["coef"] = runs["error_max_cm"] / runs["inject_delta"].abs()
    lines = ["## a. 주입 크기", "", "### 측정값", ""]
    pick = runs[(runs["group"] == "A_inj") | runs["condition_id"].isin(("B_sus_rtt400", "B_pulse_rtt400", "D_h20_rtt200"))]
    rows = [[row["condition_id"], f"{row['inject_delta']:g}", row["inject_mode"], f"{row['adj_interval_s']:g}", f"{row['set_host_fps']:g}", f"{row['set_rtt_ms']:g}", f"{row['rtt_ms']:.1f}",
             row["error_max_cm"], int(row["corr_large"]), int(row["gap_le_threshold"]), row["gap_s_min"], row["coef"]] for row in pick.to_dict("records")]
    lines += table(["조건", "Δ(cm/s)", "방식", "간격(초)", "호스트 fps", "설정 왕복(ms)", "실측 왕복(ms)", "오차 최대(cm)", "`corr_large`", "임계 이하 간격", "간격 최소(초)", "계수(오차/|Δ|, 초)"], rows)
    lines += ["### 블록별 최악 값과 크기별 추정", "", "유지형 −30 회차의 블록별 최대 계수에 |Δ|를 곱한다[추론]. A_inj 세 값의 계수가 같아 비례를 쓸 수 있다. −25는 재지 않았다.", ""]
    rows = []
    for group in ("A", "B", "D", "R"):
        part = runs[(runs["group"] == group) & (runs["inject_mode"] == "Sustained")]
        worst = part.loc[part["coef"].idxmax()]
        rows.append([group, worst["condition_id"], f"{worst['rtt_ms']:.1f}", worst["error_max_cm"], worst["coef"]] + [worst["coef"] * size for size in (20, 25, 30, 35)])
    lines += table(["묶음", "최악 조건", "실측 왕복(ms)", "오차 최대(cm)", "계수(초)", "−20 추정(cm)", "−25 추정(cm)", "−30 추정(cm)", "−35 추정(cm)"], rows)
    large = frame[(frame["corr_large"] > 0)]
    lines += ["`corr_large` > 0 회차: " + ", ".join(f"{row['run_id']} {int(row['corr_large'])}행, 오차 최대 {row['error_max_cm']:.2f} cm" for row in large.to_dict("records")), ""]
    return lines


def block_a_section(frame: pd.DataFrame) -> list[str]:
    data = frame[frame["group"] == "A"].sort_values(["mpes_cm2", "adj_interval_s"])
    rows = []
    for row in data.to_dict("records"):
        judge = run_of(row["run_id"]).trial("host_srv_judge")
        decided, good = judge[judge["result"] == "correction_decided"], judge[judge["result"] == "good"]
        rows.append([f"{row['mpes_cm2']:g} ({row['mpes_cm2'] ** .5:.2f})", f"{row['adj_interval_s']:g}", int(row["corr_decided"]), int(row["corr_sent"]), int(row["corr_dropped"]),
                     row["corr_dropped"] / row["corr_decided"], f"{row['gap_s_mean']:.3f}", f"{row['gap_s_min']:.3f}", int(row["below_mpes_corrections"]), int(row["gap_le_threshold"]), int(row["judge_good"]),
                     f"{decided['loc_diff_cm'].min():.3f}", f"{good['loc_diff_cm'].max():.3f}", row["inject_to_correction_ms"], row["error_max_cm"], f"{row['rtt_ms']:.1f}"])
    return ["## b. 블록 A 허용 기준", "", "유지형 −30 cm/s, 설정 왕복 100 ms, 30초, 회차 1개씩. 주입 앞 5초가 시행에 들어 있다. 결정 최소 = 결정된 보정의 오차 최소, 정상 최대 = 정상 판정의 오차 최대다.", ""] + \
        table(["허용 기준 cm² (cm)", "간격(초)", "결정", "전송", "버림", "버림/결정", "전송 간격 평균(초)", "최소(초)", "기준 이하 결정", "임계 이하 간격", "정상 판정", "결정 최소(cm)", "정상 최대(cm)", "주입→첫 결정(ms)", "오차 최대(cm)", "실측 왕복(ms)"], rows)


def pulse_last(run: load.Run, rtt_ms: float, gap_intervals: float) -> tuple[list[float], list[float]]:
    """펄스(묶음)마다 마지막 보정 뒤와 그 안의 나머지 재실행 직후 오차."""
    replay = h2.replay_table(run)
    send = run.trial("host_srv_send")
    sent = send[send["result"] == "corr_sent"].reset_index(drop=True)
    gap_s = rtt_ms / 1e3 + gap_intervals * float(run.info("host")["adj_interval_s"])
    ends = h2.episode_last_indices(sent["qpc_s"].to_numpy(), gap_s)
    errors = replay.drop_duplicates("target_ts").set_index("target_ts")["post_error_cm"]
    return errors.reindex(sent["pending_ts"].iloc[ends]).tolist(), errors.reindex(sent["pending_ts"].drop(sent.index[ends])).dropna().tolist()


def block_b_section(frame: pd.DataFrame, params: dict) -> list[str]:
    data = frame[frame["group"] == "B"].sort_values(["inject_mode", "set_rtt_ms"])
    rows, details = [], []
    for row in data.to_dict("records"):
        last, inner = pulse_last(run_of(row["run_id"]), row["rtt_ms"], params["episode_gap_intervals"])
        rows.append([row["inject_mode"], f"{row['set_rtt_ms']:g}", f"{row['rtt_ms']:.1f}", int(row["replays"]), int(row["replay_empty"]), row["replay_mean_all"], row["replay_mean"], int(row["replay_max"]),
                     row["post_error_cm_median"], row["post_error_cm_max"], int(row["post_error_over_mpes"]), row["post_error_last_cm_median"], row["post_error_last_cm_max"], int(row["post_error_last_missing"]), row["error_max_cm"]])
        if row["inject_mode"] == "Pulse":
            details.append([f"{row['set_rtt_ms']:g}", " ".join("빈값" if math.isnan(value) else f"{value:.3f}" for value in last), f"{np.median(inner):.2f}" if inner else ""])
    lines = ["## c. H2 둘째 절과 블록 B 주입 방식", "", "Δ = −30 cm/s. 재실행 수(전체)는 저장 이동 0개 재실행을 넣은 평균, 재실행 수(남은 것)는 뺀 평균이다. 마지막 = 보정 묶음의 끝 보정. 묶음은 `실측 왕복 + 간격 × 2`보다 긴 공백으로 끊는다.", ""]
    lines += table(["방식", "설정 왕복(ms)", "실측 왕복(ms)", "재실행 횟수", "0개 재실행", "재실행 수(전체)", "재실행 수(남은 것)", "최대", "직후 오차 중앙(cm)", "최대(cm)", "허용 기준 초과", "마지막 중앙(cm)", "마지막 최대(cm)", "마지막 빈값", "누적 오차 최대(cm)"], rows)
    lines += ["펄스별 마지막 재실행 직후 오차(cm)와 그 앞 재실행 중앙값", ""] + table(["설정 왕복(ms)", "펄스 1~4", "펄스 중 재실행 중앙(cm)"], details)
    rows = []
    for mode, part in data.groupby("inject_mode"):
        for name, x in (("실측", part["rtt_ms"]), ("설정", part["set_rtt_ms"])):
            fit = h2.fit_line(x, part["replay_mean_all"])
            rows.append([mode, name, len(part), fit["slope_per_100ms"], fit["intercept"], f"{fit['r2']:.4f}"])
        kept = part.dropna(subset=["replay_mean"])
        fit = h2.fit_line(kept["rtt_ms"], kept["replay_mean"])
        rows.append([mode, "실측, 0개 재실행 뺌", len(kept), fit["slope_per_100ms"], fit["intercept"], f"{fit['r2']:.4f}"])
    lines += ["직선 맞춤", ""] + table(["방식", "x축", "회차", "기울기(개/왕복 100 ms)", "절편(개)", "R²"], rows)
    part = data[data["inject_mode"] == "Sustained"]
    fit = h2.fit_line(part["rtt_ms"], part["post_error_cm_median"])
    lines += [f"유지형 재실행 직후 오차 중앙(cm) 대 실측 왕복(ms) 직선: 기울기 {fit['slope_per_100ms'] * 10:.1f} cm/s, 절편 {fit['intercept']:.2f} cm, R² {fit['r2']:.4f}, 회차 {fit['n']}. 주입 크기 30 cm/s와 비교한다.", ""]
    return lines


def angle_stats(run: load.Run, params: dict) -> dict:
    """입력 파일 하나의 회차. 손실 사건과 첫 판정을 h3와 같은 방법으로 연결하고 각도별 비율을 낸다."""
    send, move, judge = run.table("client_cli_send"), run.table("host_srv_move"), run.table("host_srv_judge")
    low, high = h3.s3_crosscheck.window(run.dir)
    rpcs = h3.rpc_table(send, move, low, high)
    events = h3.loss_events(rpcs, params["change_angle_deg"])
    heads = h3.episode_heads(judge[judge["client_ts"].astype(float).between(low, high)])
    links = h3.link_heads(heads, rpcs, events, params["link_window_rpcs"])
    near = set(links.loc[links["event"] >= 0, "event"])
    accel = rpcs[["accel_x", "accel_y", "accel_z"]].to_numpy()
    steps = np.array([h3.angle_deg(accel[i], accel[i + 1]) for i in range(len(rpcs) - 1)])
    out = {"steps_p50": float(np.median(steps)), "step_max": float(steps.max()), "linked": len(near), "events": len(events), "important": float(rpcs["important"].mean())}
    linked = events.iloc[sorted(near)] if near else events.iloc[:0]
    for angle in ANGLES:
        out[f"base_{angle:g}"] = float((steps > angle).mean())
        out[f"linked_{angle:g}"] = float((linked["angle_deg"] > angle).mean()) if len(linked) else math.nan
        out[f"all_{angle:g}"] = float((events["angle_deg"] > angle).mean()) if len(events) else math.nan
    speed_steps = h3.velocity_steps(run.table("client_cli_pose"))
    changing = h3.velocity_changing(rpcs, events, speed_steps, params["speed_change_cm_s"])
    out["changing_all"] = float(changing.mean()) if len(changing) else math.nan
    out["changing_frames"] = float((speed_steps.dropna() > params["speed_change_cm_s"]).mean())  # 준비 구간 프레임 포함. 판정 값은 시행 구간(h3.speed_metrics)이다
    size = np.linalg.norm(accel, axis=1)
    moved = np.array([max(abs(size[i] - size[row.next]) for i in range(row.start, row.end + 1)) > 1 or row.angle_deg > params["change_angle_deg"] if row.next >= 0 else False
                      for row in events.itertuples()], bool)
    out["input_base"] = float(((np.abs(np.diff(size)) > 1) | (steps > params["change_angle_deg"])).mean())
    for window in (1, 3, 6):
        reach = h3.link_heads(heads, rpcs, events, window)
        members = np.isin(np.arange(len(events)), reach.loc[reach["event"] >= 0, "event"].unique())
        out[f"w{window}"] = int(members.sum())
        out[f"w{window}_input"] = int((members & moved).sum())
        out[f"w{window}_changing"] = int((members & changing).sum())
    out["input_events"] = int(moved.sum())
    out["linked_angle_med"] = float(linked["angle_deg"].median()) if len(linked) else math.nan
    out["other_angle_med"] = float(events.drop(index=sorted(near))["angle_deg"].median()) if len(events) > len(near) else math.nan
    out["linked_multi"] = float((linked["length"] >= 2).mean()) if len(linked) else math.nan
    out["all_multi"] = float((events["length"] >= 2).mean()) if len(events) else math.nan
    return out


def over_acked(run: load.Run) -> float:
    """확인된 이동 대비 가속 방향 25.84° 초과인 New 이동의 비율. s4_check.important_row와 같은 계산이다."""
    send = run.table("client_cli_send")
    new = send[(send["move_type"] == "New") & send["frame"].isin(run.trial_frames("client"))]
    accel = {stamp: vector for stamp, vector in zip(send["ts"], send[["accel_x", "accel_y"]].to_numpy())}
    answers = run.table("client_cli_resp")[["frame", "target_ts"]].to_numpy()
    over, total, cursor, acked = 0, 0, 0, None
    for frame, stamp in zip(new["frame"], new["ts"]):
        while cursor < len(answers) and answers[cursor][0] <= frame:
            acked = answers[cursor][1]
            cursor += 1
        if acked not in accel:
            continue
        now, old = accel[stamp], accel[acked]
        size = np.linalg.norm(now) * np.linalg.norm(old)
        if size == 0:
            continue
        total += 1
        over += float(np.dot(now, old) / size) < 0.9
    return over / total if total else math.nan


def block_c_section(frame: pd.DataFrame, params: dict) -> list[str]:
    data = frame[frame["group"].isin(("C", "C_rot"))].sort_values(["input_file", "set_loss_pct"])
    rows, shape, links = [], [], []
    for row in data.to_dict("records"):
        run = run_of(row["run_id"])
        stat = angle_stats(run, params)
        if row["set_loss_pct"] > 0:
            links.append([row["input_file"], f"{row['set_loss_pct']:g}", stat["events"], int(row["episodes"]), *[f"{stat[f'w{w}']} ({stat[f'w{w}'] / stat['events'] * 100:.1f}%)" for w in (1, 3, 6)],
                          f"{stat['w1_input']}/{stat['w1']}", f"{stat['w3_input']}/{stat['w3']}", f"{stat['w6_input']}/{stat['w6']}", f"{stat['input_events']}/{stat['events']}", f"{stat['input_base']:.3f}",
                          f"{stat['w1_changing']}/{stat['w1']}", f"{stat['w6_changing']}/{stat['w6']}", f"{stat['changing_all']:.2f}", f"{stat['changing_frames']:.2f}"])
        rows.append([row["input_file"], f"{row['set_loss_pct']:g}", row["rpc_loss_pct"], int(row["corr_sent"]), row["corr_sent_per_min"], int(row["corr_large"]), row["error_max_cm"], f"{over_acked(run) * 100:.1f}",
                     f"{stat['important'] * 100:.1f}", int(row["episodes"]), int(row["episodes_linked"]), int(row["episodes_linked_wide"]), row["episode_distance_hist"]])
        if row["set_loss_pct"] > 0:
            shape.append([row["input_file"], f"{row['set_loss_pct']:g}", stat["events"], stat["linked"], stat["steps_p50"], stat["step_max"]]
                         + [f"{stat[f'linked_{a:g}']:.2f} / {stat[f'all_{a:g}']:.2f} / {stat[f'base_{a:g}']:.3f}" if stat["linked"] else f" / {stat[f'all_{a:g}']:.2f} / {stat[f'base_{a:g}']:.3f}" for a in ANGLES]
                         + [f"{row['ack_linked_changed']:.0f}/{row['ack_linked_changed'] + row['ack_linked_other']:.0f}", row["base_rate_ack"], stat["linked_angle_med"], stat["other_angle_med"], stat["linked_multi"], stat["all_multi"]])
    lines = ["## d. 회전 속도와 입력 파일", "", "설정 왕복 100 ms, 주입 없음, 60초, 회차 1개씩. 손실은 클라이언트 송신에만 걸었다. 25.8° 초과 = 확인된 이동 대비 가속 방향(0 벡터 제외).", ""]
    lines += table(["입력", "손실 설정(%)", "실제 손실(%)", "전송", "보정/분", "`corr_large`", "오차 최대(cm)", "25.8° 초과(%)", "`important`(%)", "보정 사건", "직전 손실 연결", "6 RPC 안 연결", "RPC 거리 분포"], rows)
    lines += ["연결된 손실의 입력 전환 비율. 칸은 `연결된 손실 / 모든 손실 / 모든 이동(기대)`의 비율이고, 각도는 손실 이동과 다음 이동의 가속 방향 차이다.", ""]
    lines += ["연결 창별 손실 사건. 입력 전환 = 손실 이동과 다음 이동의 가속 크기 차 > 1(`AccelMagThreshold`) 또는 방향 차 > 5°. 속도 변화 = 그 프레임의 클라이언트 속도 벡터 변화 > 1 cm/s(`cli_pose`). 창은 첫 판정과 손실 끝 사이 RPC 수다.", ""]
    lines += table(["입력", "손실 설정(%)", "손실 사건", "보정 사건", "1 RPC 창 연결(손실 대비)", "3 RPC", "6 RPC", "입력 전환 1 RPC", "3 RPC", "6 RPC", "모든 손실 중 전환", "모든 이동 중 전환", "속도 변화 1 RPC", "6 RPC", "모든 손실 중 속도 변화", "모든 프레임 중 속도 변화"], links)
    lines += table(["입력", "손실 설정(%)", "손실 사건", "연결", "이동 사이 각도 중앙(°)", "최대(°)", "1° 초과", "5° 초과", "25.84° 초과", "확인 기준(0→1)", "확인 기대", "연결 각도 중앙(°)", "그 밖 각도 중앙(°)", "연결 중 연속 손실", "전체 중 연속 손실"], shape)
    return lines


def gap_seconds(sent: pd.DataFrame) -> str:
    counts = sent["since_adj_s"].iloc[1:].round(3).value_counts().head(3)
    return " ".join(f"{value:.3f}:{count}" for value, count in counts.items())


def block_d_section(frame: pd.DataFrame) -> list[str]:
    data = frame[frame["group"] == "D"].sort_values(["set_host_fps", "set_rtt_ms"], ascending=[False, True])
    rows, extra, none_rows = [], [], []
    for row in data.to_dict("records"):
        histogram = {int(key): value for key, value in json.loads(row["gap_frames_hist"]).items()}
        total = sum(histogram.values())
        ordered = sorted(histogram.items(), key=lambda item: -item[1])
        fps = row["set_host_fps"]
        # 03 7절 기준과 계단: 0.1초를 넘는 첫 프레임 수와 그 앞 프레임 수. 60은 6·7, 45는 4·5, 30은 3·4, 20은 2·3이다.
        ceil = math.floor(0.1 * fps + 1e-9) + 1
        pair = (ceil - 1, ceil)
        share = sum(histogram.get(key, 0) for key in pair) / total
        rows.append([f"{fps:g}", f"{row['set_rtt_ms']:g}", f"{row['rtt_ms']:.1f}", f"{row['host_rtt_ms']:.1f}", total, " ".join(f"{key}:{value / total * 100:.1f}%" for key, value in ordered[:4]), f"{pair[0]}·{pair[1]}", f"{share * 100:.1f}%",
                     f"{ceil / fps:.3f}", row["gap_s_mean"], row["gap_s_min"], row["gap_frames_mean"], row["arrival_mean_ms"], row["arrival_send_mean_ms"], row["skipped_share"], row["corr_sent_per_min"]])
        run = run_of(row["run_id"])
        send = run.trial("host_srv_send")
        sent = send[send["result"] == "corr_sent"]
        trip = h4.trip_times(sent, run.table("client_cli_send"), run.table("client_cli_adjust"))
        extra.append([f"{fps:g}", f"{row['set_rtt_ms']:g}", f"{row['rtt_ms']:.1f}", len(trip), trip.mean(), trip.median(), trip.mean() - row["rtt_ms"], (trip.mean() - row["rtt_ms"]) / (1000 / fps), row["inject_to_correction_ms"]])
        moved = run.table("host_srv_move")
        frames = run.trial("host_frame")["frame"]
        empty = 1 - frames.isin(moved.loc[moved["move_type"] == "New", "frame"]).mean()
        waited = 0
        marks = sent["frame"].to_numpy()
        for start, end in zip(marks[:-1], marks[1:]):
            part = send[(send["frame"] > start) & (send["frame"] < end)]
            waited += int((part["since_adj_s"] > 0.1).sum())
        none_rows.append([f"{fps:g}", f"{row['set_rtt_ms']:g}", f"{empty * 100:.1f}%", waited, f"{waited / total * 100:.1f}%", f"{gap_seconds(sent)}"])
    lines = ["## e. H4 호스트 프레임률", "", "유지형 −30 cm/s, 보정 간격 0.1초, 30초, 회차 1개씩. 도착 지연 = 결정 → 클라이언트 수신(`qpc_s`). 건너뜀 = 같은 프레임 보정 뒤 판정 건너뜀 비율.", ""]
    lines += table(["호스트 fps", "설정 왕복(ms)", "실측 왕복(ms)", "호스트 왕복(ms)", "간격 수", "프레임 수 분포 상위", "0.1초 경계 프레임", "비율", "계산 간격(초)", "평균 간격(초)", "최소(초)", "평균(프레임)", "도착 지연(ms)", "전송→수신(ms)", "건너뜀", "보정/분"], rows)
    lines += ["이동 송신 → 그 이동의 보정 수신(왕복 경로 전체). 초과 = 평균 − 실측 왕복.", ""]
    lines += ["보낼 수 있었는데 안 보낸 프레임. 빈 프레임 = NewMove를 하나도 받지 않은 호스트 프레임. 대기 = 직전 전송 뒤 0.1초가 지났는데 다음 전송까지 지나간 프레임(`srv_send` 결과 none). 초 값 = `since_adj_s` 상위 값과 개수.", ""]
    lines += table(["호스트 fps", "설정 왕복(ms)", "빈 프레임", "대기 프레임", "간격당 대기", "전송 간격 초 값"], none_rows)
    repeated = frame[frame["group"] == "R"]
    total = {}
    for text_value in repeated["gap_frames_hist"]:
        for key, value in json.loads(text_value).items():
            total[int(key)] = total.get(int(key), 0) + value
    count = sum(total.values())
    lines += [f"R 5회차 합(호스트 60 fps, 설정 왕복 100 ms, 60초): " + " ".join(f"{key}:{value / count * 100:.1f}%" for key, value in sorted(total.items())) + f". 6·7프레임 {(total.get(6, 0) + total.get(7, 0)) / count * 100:.1f}%, 6·7·8프레임 {(total.get(6, 0) + total.get(7, 0) + total.get(8, 0)) / count * 100:.1f}%.", ""]
    lines += table(["호스트 fps", "설정 왕복(ms)", "실측 왕복(ms)", "짝", "평균(ms)", "중앙(ms)", "초과(ms)", "초과(호스트 프레임)", "주입→첫 결정(ms)"], extra)
    return lines


METRICS = [("corr_decided", "결정"), ("corr_sent", "전송"), ("corr_dropped", "버림"), ("gap_s_mean", "전송 간격 평균(초)"), ("gap_frames_mean", "전송 간격(프레임)"), ("replay_mean", "재실행 수"), ("post_error_cm_median", "직후 오차 중앙(cm)"),
           ("error_mean_cm", "누적 오차 평균(cm)"), ("error_p95_cm", "누적 오차 95%(cm)"), ("error_max_cm", "누적 오차 최대(cm)"), ("arrival_mean_ms", "도착 지연(ms)"), ("rtt_ms", "실측 왕복(ms)"), ("host_rtt_ms", "호스트 왕복(ms)")]


def block_r_section(frame: pd.DataFrame) -> list[str]:
    data = frame[frame["group"] == "R"]
    rows = []
    for column, label in METRICS:
        values = data[column].astype(float)
        cv = values.std(ddof=1) / values.mean() * 100
        half = 2.776 * values.std(ddof=1) / math.sqrt(len(values))  # t(0.975, 4)
        rows.append([label, values.mean(), values.std(ddof=1), f"{cv:.2f}%", values.min(), values.max(), half])
    lines = ["## f. 반복 횟수", "", f"같은 조건 {len(data)}회차(유지형 −30 cm/s, 설정 왕복 100 ms, 60초). 무리: 왕복 {data['rtt_ms'].min():.1f}~{data['rtt_ms'].max():.1f} ms라 이번 다섯은 모두 낮은 무리다.", ""]
    return lines + table(["지표", "평균", "표준편차", "변동계수", "최소", "최대", "95% 신뢰 반폭(n=5)"], rows)


def block_e_section(frame: pd.DataFrame, params: dict) -> list[str]:
    from analysis import block_e
    data = frame[frame["group"] == "E"].sort_values(["predict", "set_rtt_ms"])
    rows = []
    for row in data.to_dict("records"):
        run = run_of(row["run_id"])
        begun = block_e.input_onsets(run.table("client_cli_input"))
        begun = begun[begun["frame"].isin(run.trial_frames("client"))]
        where = block_e.positions(run)
        one = np.array(block_e.reaction_latency(where, begun["qpc_s"], params["motion_threshold_cm"])) * 1e3
        low = np.array(block_e.reaction_latency(where, begun["qpc_s"], params["motion_threshold_low_cm"])) * 1e3
        rows.append([row["predict"], f"{row['set_rtt_ms']:g}", f"{row['rtt_ms']:.1f}", len(begun), float(np.nanmedian(one)), f"{np.nanmin(one):.1f}~{np.nanmax(one):.1f}", float(np.nanmedian(low)), float(np.nanmedian(one)) - row["rtt_ms"], int(row["corr_sent"]) if not math.isnan(row["corr_sent"]) else None])
    lines = ["## g. 블록 E 반응 지연", "", "손실 0, 호스트·클라이언트 60 fps, `stopgo_1_2`(정지 1초·직진 2초), 30초, 회차 1개씩. 입력 시작 → 화면 위치가 임계값을 넘은 프레임(`cli_pose`).", ""]
    return lines + table(["폰", "설정 왕복(ms)", "실측 왕복(ms)", "입력 시작", "1 cm 중앙(ms)", "최소~최대(ms)", "0.1 cm 중앙(ms)", "1 cm − 실측 왕복(ms)", "전송 보정"], rows)


def cluster_section(clusters: pd.DataFrame) -> list[str]:
    rows = []
    for group, part in clusters.groupby("set_rtt_ms"):
        rows.append([f"{group:g}", len(part), int(part["high"].sum()), " ".join(f"{value:.0f}" for value in sorted(part["rtt_ms"]))])
    return ["## h. 왕복 두 무리", "", "호스트·클라이언트 60 fps 회차. 표 전체는 `validation.md`다.", ""] + table(["설정 왕복(ms)", "회차", "높은 무리", "회차별 실측 왕복(ms)"], rows)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=REPO / "results" / "prelim")
    parser.add_argument("--root", type=Path, default=REPO / "Runs")
    args = parser.parse_args()
    reuse.use_root(args.root.resolve())
    params = yaml.safe_load((args.out / "params_used.yaml").read_text(encoding="utf-8"))
    frame = pd.read_csv(args.out / "per_run.csv")
    clusters = cluster_frame(frame)
    lines = ["# S8 결정 자료 표", "", "`tools/s8_tables.py`가 `per_run.csv`와 원자료에서 낸다. 지연은 왕복이고, 왕복 R은 서버·클라이언트에 편도 R/2씩 걸었다. 가설 판정이 아니다.", ""]
    lines += injection_section(frame) + block_a_section(frame) + block_b_section(frame, params) + block_c_section(frame, params)
    lines += block_d_section(frame) + block_r_section(frame) + block_e_section(frame, params) + cluster_section(clusters)
    (args.out / "decision_tables.md").write_text("\n".join(lines), encoding="utf-8")
    path = args.out / "validation.md"
    base = path.read_text(encoding="utf-8").split(MARK)[0].rstrip() + "\n\n"
    path.write_text(base + "\n".join(validation_extra(frame, clusters)), encoding="utf-8")
    print(f"{args.out / 'decision_tables.md'}, {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
