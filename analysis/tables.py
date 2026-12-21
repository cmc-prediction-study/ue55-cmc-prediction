"""per_run.csv, per_condition.csv, per_condition.md, fits.csv."""
import math

import pandas as pd

from . import block_e, common, conditions, h1, h2, h3, h4
from .align import check as alignment_check

# 보고서용 짧은 표. 절 이름, 지표 열, 표 머리글.
REPORT_TABLES = [
    ("H1 보정 결정과 전송", "corr_sent", [("corr_decided", "결정"), ("corr_sent", "전송"), ("corr_dropped", "버림"),
                                     ("below_mpes_corrections", "기준 이하 결정"), ("gap_s_mean", "전송 간격(초)"),
                                     ("gap_le_threshold", "임계 이하 간격"), ("skipped_same_frame", "같은 프레임 건너뜀"),
                                     ("inject_to_correction_ms", "주입→첫 보정(ms)")]),
    ("H2 재실행", "replay_mean", [("rtt_ms", "실제 왕복(ms)"), ("replay_mean", "재실행 수"), ("post_error_cm_median", "직후 오차 중앙(cm)"),
                               ("post_error_cm_p95", "직후 오차 95%(cm)"), ("post_error_missing", "계산 못 함"), ("screen_cm_median", "화면 거리 중앙(cm)"),
                               ("extra_per_first_rtt", "첫 보정당 추가 보정")]),
    ("H3 손실과 보정", "rpcs", [("rpc_loss_pct", "실제 손실(%)"), ("loss_events_multi", "연속 손실"), ("corr_sent_per_min", "보정/분"),
                           ("episodes", "보정 사건"), ("episodes_linked", "직전 손실 연결")]),
    ("H4 호스트 프레임과 간격", "gap_frames_mean", [("rtt_ms", "실제 왕복(ms)"), ("gap_frames_mean", "간격(프레임)"), ("gap_s_mean", "간격(초)"),
                                           ("arrival_mean_ms", "도착 지연(ms)"), ("skipped_share", "건너뜀 비율")]),
    ("블록 E 반응 지연", "reaction_ms", [("rtt_ms", "실제 왕복(ms)"), ("reaction_ms", "반응 지연(ms)"), ("reaction_frames", "반응 지연(프레임)"), ("reaction_low_ms", "첫 이동(ms)")]),
    ("누적 오차", "error_mean_cm", [("error_mean_cm", "평균(cm)"), ("error_p95_cm", "95%(cm)"), ("error_max_cm", "최대(cm)"),
                                ("error_max_ratio", "최대/캡슐 반지름")]),
]
LABEL_COLUMNS = ("run_id", "kind", "block", "set", "group", "rep", "order", "condition_id", "inject_mode", "inject_delta", "inject_start", "inject_duration",
                 "inject_period", "inject_count", "input_file", "pattern",
                 "predict", "extra_args", "fg_during", "episode_distance_hist", "gap_frames_hist")


def analyze_run(run, params: dict) -> dict:
    row = conditions.condition(run) | common.rtt(run) | common.frames(run) | common.phase(run) | common.foreground(run) | alignment_check(run)
    row |= common.error_metrics(run) | h1.metrics(run) | h2.metrics(run, row["rtt_ms"], params) | h3.metrics(run, params)
    row |= h4.metrics(run, row["rtt_ms"]) | block_e.metrics(run, params)
    row["condition"] = conditions.condition_key(row)
    return row


def per_run(runs: list, params: dict) -> pd.DataFrame:
    return pd.DataFrame([analyze_run(run, params) for run in runs])


def per_condition(frame: pd.DataFrame) -> pd.DataFrame:
    """조건별 평균, 표준편차(n−1), 회차 수. 회차가 하나면 표준편차는 빈 값이다."""
    numeric = [column for column in frame.columns if column not in LABEL_COLUMNS and column != "condition"
               and pd.api.types.is_numeric_dtype(frame[column]) and not pd.api.types.is_bool_dtype(frame[column])]
    rows = []
    for name, group in frame.groupby("condition", sort=True):
        row = {"condition": name, "n_runs": len(group), "block": group["block"].iloc[0], "kind": "/".join(sorted(set(group["kind"])))}
        for column in numeric:
            row[f"{column}_mean"] = group[column].mean()
            row[f"{column}_std"] = group[column].std(ddof=1)
        if "rpcs" in group and group["rpcs"].notna().any():
            row |= h3.pooled(group.dropna(subset=["rpcs"]))
        rows.append(row)
    return pd.DataFrame(rows)


def fits(frame: pd.DataFrame, min_levels: int) -> pd.DataFrame:
    """주입 방식별 직선 맞춤. 설정 왕복 지연 수가 모자라면 맞추지 않고 이유를 적는다."""
    rows = []
    # 주입 없는 회차만 있으면(블록 E만 넣을 때) 이 열이 아예 없다. 맞춤은 블록 B 회차만 쓴다.
    data = h2.with_replay_y(conditions.in_block(frame, "B")).dropna(subset=["replay_y"]) if "replay_mean" in frame else frame.iloc[:0]
    for mode, group in data.groupby("inject_mode"):
        levels = group["set_rtt_ms"].nunique()
        base = {"inject_mode": mode, "levels": int(levels), "n": len(group)}
        if levels < min_levels:
            rows.append(base | {"note": f"설정 왕복 지연 {levels}개라 맞추지 않음"})
        else:
            rows.append(base | h2.fit_line(group["rtt_ms"], group["replay_y"]) | {"note": ""})
    return pd.DataFrame(rows, columns=["inject_mode", "levels", "n", "slope_per_100ms", "intercept", "r2", "note"])


def pulses(runs: list, frame: pd.DataFrame, params: dict) -> pd.DataFrame:
    """블록 B 순간형 회차의 보정 묶음 표(H2 ②의 펄스별 값, pulses.csv)."""
    if "inject_mode" not in frame or "rtt_ms" not in frame:
        return pd.DataFrame()
    chosen = conditions.in_block(frame, "B")
    rtt = chosen[chosen["inject_mode"] == "Pulse"].set_index("run_id")["rtt_ms"]
    return pd.DataFrame([row for run in runs if run.id in rtt.index for row in h2.pulse_rows(run, float(rtt[run.id]), params)])


def rtt_high(frame: pd.DataFrame) -> pd.Series:
    """실측 왕복이 약 한 프레임 큰 회차(높은 무리). 같은 분석 묶음 안 (설정 왕복, 호스트 fps)별 최솟값보다 common.CLUSTER_GAP_MS 넘게 크다.
    S8·S10과 같은 규칙이다. 판정에는 쓰지 않는다(그림 표지와 민감도 절)."""
    low = frame.groupby(["set_rtt_ms", "set_host_fps"])["rtt_ms"].transform("min")
    return (frame["rtt_ms"] - low) > common.CLUSTER_GAP_MS


def _cell(row, column: str) -> str:
    mean, std = row.get(f"{column}_mean"), row.get(f"{column}_std")
    if mean is None or pd.isna(mean):
        return ""
    text = f"{mean:.2f}".rstrip("0").rstrip(".") if mean % 1 else f"{mean:.0f}"
    if std is not None and not pd.isna(std):
        text += f" ± {std:.2f}"
    return text


def markdown(condition_frame: pd.DataFrame, fit_frame: pd.DataFrame) -> str:
    lines = ["# 조건별 표", "", "값은 회차 평균 ± 표준편차(회차 2개 이상일 때)다. 왕복은 클라이언트 `ExactPing`의 시행 구간 중앙값이다.", ""]
    for title, gate, columns in REPORT_TABLES:
        present = condition_frame[condition_frame[f"{gate}_mean"].notna()] if f"{gate}_mean" in condition_frame else condition_frame.iloc[:0]
        lines += [f"## {title}", ""]
        if present.empty:
            lines += ["자료 없음.", ""]
            continue
        lines += ["| 조건 | 회차 | " + " | ".join(label for _, label in columns) + " |", "|---|---|" + "---|" * len(columns)]
        for row in present.to_dict("records"):
            lines.append(f"| {row['condition']} | {row['n_runs']} | " + " | ".join(_cell(row, column) for column, _ in columns) + " |")
        lines.append("")
    if "h3_direct_share" in condition_frame:
        lines += _h3_lines(condition_frame)
    lines += ["## H2 직선 맞춤", ""]
    if fit_frame.empty:
        lines += ["자료 없음.", ""]
    else:
        lines += ["| 주입 방식 | 설정 왕복 수 | 회차 | 기울기(개/왕복 100 ms) | R² | 비고 |", "|---|---|---|---|---|---|"]
        for row in fit_frame.to_dict("records"):
            slope = "" if pd.isna(row["slope_per_100ms"]) else f"{row['slope_per_100ms']:.2f}"
            r2 = "" if pd.isna(row["r2"]) else f"{row['r2']:.3f}"
            lines.append(f"| {row['inject_mode']} | {row['levels']} | {row['n']} | {slope} | {r2} | {row['note']} |")
        lines.append("")
    return "\n".join(lines)


def _h3_lines(condition_frame: pd.DataFrame) -> list[str]:
    def number(value, digits=2):
        return "" if value is None or (isinstance(value, float) and math.isnan(value)) else f"{value:.{digits}f}"

    lines = ["## H3 입력이 바뀌기 직전 손실의 집중", "",
             "연결된 손실 = 보정 사건 첫 판정 바로 앞 RPC의 손실. 직접 = 손실 이동과 다음 이동의 가속 방향 차이. 확인 = 마지막 확인 이동 대비 중요 이동으로 처음 바뀜(`important` 0→1). 회차를 합쳐 계산한다.", "",
             "| 조건 | 연결된 손실 | 직접: 비율 / 기대 / 배수 / p | 직접: 바뀐 손실 뒤 보정 / 그 밖 손실 뒤 보정 | 확인: 비율 / 기대 / 배수 / p |", "|---|---|---|---|---|"]
    for row in condition_frame.dropna(subset=["h3_direct_share"]).to_dict("records"):
        lines.append(f"| {row['condition']} | {row['h3_direct_linked']:.0f} | "
                     f"{number(row['h3_direct_share'])} / {number(row['h3_direct_base_rate'], 3)} / {number(row['h3_direct_lift'], 1)} / {number(row['h3_direct_fisher_p'], 4)} | "
                     f"{number(row['h3_direct_follow_changed'])} / {number(row['h3_direct_follow_other'])} | "
                     f"{number(row['h3_ack_share'])} / {number(row['h3_ack_base_rate'], 3)} / {number(row['h3_ack_lift'], 1)} / {number(row['h3_ack_fisher_p'], 4)} |")
    return lines + [""]
