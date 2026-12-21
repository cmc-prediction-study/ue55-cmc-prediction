"""validation.md: 도구 검증표. 엔진 로그와 손실 대조는 s3_crosscheck의 출력을 그대로 읽는다."""
import re
from collections import defaultdict

import pandas as pd

from .reuse import cells, s3_crosscheck
from .s3_expected import EXPECTED

LOSS_LINE = re.compile(r"보낸 RPC (\d+), New가 안 온 RPC (\d+) = ([\d.]+)% \(설정 (\d+)%, 95% 범위 ([\d.]+)~([\d.]+)%\)")


def _moved(frame: pd.DataFrame) -> pd.DataFrame:
    """s3_crosscheck.window를 부를 수 있는 회차. 시행 안에 이동이 있다."""
    return frame[frame["rpcs"].notna()] if "rpcs" in frame else frame.iloc[:0]


def rtt_section(frame: pd.DataFrame) -> list[str]:
    lines = ["## 설정 대 실제 왕복 지연", "", "왕복이다. 실제 값은 클라이언트 `ExactPing`의 시행 구간 중앙값이다.", "",
             "| 설정 왕복(ms) | 회차 | 실제 최소 | 실제 중앙 | 실제 최대 | 실제−설정 중앙 | 회차별 값 |", "|---|---|---|---|---|---|---|"]
    for level, group in frame.groupby("set_rtt_ms"):
        values = sorted(group["rtt_ms"])
        middle = group["rtt_ms"].median()
        lines.append(f"| {level:g} | {len(group)} | {values[0]:.1f} | {middle:.1f} | {values[-1]:.1f} | {middle - level:+.1f} | "
                     + " ".join(f"{value:.0f}" for value in values) + " |")
    return lines + [""]


def loss_section(frame: pd.DataFrame) -> list[str]:
    lines = ["## 설정 대 실제 손실률", "", "`s3_crosscheck.loss_report`의 값이다. 클라이언트 송신에만 건 손실이고 RPC 단위다.", "",
             "| 회차 | 설정 | 보낸 RPC | 손실 | 실제 | 95% 범위 | 범위 안 |", "|---|---|---|---|---|---|---|"]
    moved = _moved(frame)
    for row in moved[moved["set_loss_pct"] > 0].to_dict("records"):
        match = next(found for line in s3_crosscheck.loss_report(row["run_id"]) if (found := LOSS_LINE.search(line)))
        sent, lost, rate, setting, low, high = match.groups()
        inside = float(low) <= float(rate) <= float(high)
        lines.append(f"| {row['run_id']} | {setting}% | {sent} | {lost} | {rate}% | {low}~{high}% | {'O' if inside else 'X'} |")
    return lines + [""]


def log_section(frame: pd.DataFrame) -> list[str]:
    lines = ["## 엔진 로그 대조", "", "`s3_crosscheck.engine_log_report`를 회차별로 부르고 항목별로 합쳤다. 표본 없음은 그 사건이 없다는 뜻이다.", ""]
    moved = _moved(frame)
    runs = moved[moved["engine_logs"]]["run_id"].tolist()
    if not runs:
        return lines + ["엔진 로그 회차 없음.", ""]
    totals = defaultdict(lambda: [0, 0, 0])
    for run_id in runs:
        for line in s3_crosscheck.engine_log_report(run_id):
            parts = cells(line) if line.startswith("|") else []
            if len(parts) >= 5 and parts[1].isdigit():
                for index in range(3):
                    totals[parts[0]][index] += int(parts[index + 1])
    lines += [f"회차: {', '.join(runs)}", "", "| 대조 | 왼쪽 | 오른쪽 | 일치 | 일치율 |", "|---|---|---|---|---|"]
    for name, (left, right, matched) in totals.items():
        total = max(left, right)
        rate = f"{matched / total * 100:.1f}%" if total else "표본 없음"
        lines.append(f"| {name} | {left} | {right} | {matched} | {rate} |")
    return lines + [""]


def overhead_section(frame: pd.DataFrame) -> list[str]:
    """계측 말고 조건이 같은 회차끼리 묶어 나란히 낸다."""
    lines = ["## 계측 켬/끔 프레임 시간", "", "호스트 `real_delta_s`, 시행 구간이다. 계측 끔은 S3 표가 없는 회차다(S2 회차 포함). 25 ms 초과는 60fps 기준 값이다.", "",
             "| 조건 | 계측 | 회차 | 중앙 ms | 95% ms | 최대 ms | 25 ms 초과 | 왕복 중앙 ms |", "|---|---|---|---|---|---|---|---|"]
    columns = ["set_rtt_ms", "set_loss_pct", "set_host_fps", "set_client_fps", "mpes_cm2", "adj_interval_s", "extra_args", "engine_logs"]
    for key, group in frame.groupby(columns):
        if group["instrument"].nunique() < 2:
            continue
        name = f"왕복 {key[0]:g} 손실 {key[1]:g} {key[6]}".strip()
        for on, part in group.groupby("instrument"):
            lines.append(f"| {name} | {'켬' if on else '끔'} | {len(part)} | {part['host_frame_median_ms'].mean():.2f} | {part['host_frame_p95_ms'].mean():.2f} | "
                         f"{part['host_frame_max_ms'].max():.2f} | {int(part['host_over_25ms'].sum())} | {part['rtt_ms'].median():.1f} |")
    return lines + [""]


def alignment_section(frame: pd.DataFrame) -> list[str]:
    lines = ["## 시각 정렬", "", "보간 기준은 호스트 frame 표다. 호스트 사건 오차 = 보간한 값 − 자기 `world_s`. 편도 = 보간한 수신 시각 − RPC로 받은 서버 `world_s`(지연 편도). 도착 지연 차이 = `qpc_s` 차와 보간한 시각 차의 최대 차이.", "",
             "| 회차 | 왕복 설정 | qpc 증가 | `qpc−world` 폭 ms | 호스트 사건 오차 ms | 시작 편도 ms | 끝 편도 ms | 범위 밖 클라이언트 행 | 도착 지연 차이 ms |", "|---|---|---|---|---|---|---|---|---|"]
    for row in frame.to_dict("records"):
        diff = row.get("arrival_aligned_diff_max_ms")
        diff = "" if diff is None or pd.isna(diff) else f"{diff:.2f}"
        lines.append(f"| {row['run_id']} | {row['set_rtt_ms']:g} | {'O' if row['align_qpc_increasing'] else 'X'} | {row['align_offset_spread_ms']:.2f} | "
                     f"{row['align_host_event_error_ms']:.2f} | {row['align_oneway_start_ms']:.1f} | {row['align_oneway_end_ms']:.1f} | {row['align_client_out_of_range']} | {diff} |")
    if "arrival_aligned_diff_max_ms" in frame and frame["arrival_aligned_diff_max_ms"].notna().any():
        lines += ["", f"도착 지연은 `qpc_s` 차로 잰다(`data_schema.md` 규칙 4). 보간한 서버 시각으로 잰 값과의 차이는 전 회차 최대 {frame['arrival_aligned_diff_max_ms'].max():.2f} ms다."]
    return lines + [""]


def foreground_section(frame: pd.DataFrame) -> list[str]:
    left = frame[frame["fg_left_client"]]
    lines = ["## 포그라운드 이탈", "", f"manifest `foreground.during`의 1초 표본이다. {len(frame)}회차 중 {len(left)}회차에서 시행 중 클라이언트가 아닌 프로세스가 앞에 있었다. 지표에서 빼지 않고 표시만 한다. 이탈 비율은 manifest에 표본 목록이 없어 프로세스가 클라이언트와 섞인 회차는 알 수 없다. 25 ms 초과는 60fps 기준 값이라 호스트 30fps 회차에서는 뜻이 없다.", "",
             "| 회차 | 종류 | 시행 중 포그라운드 | 이탈 비율 | 클라이언트 25 ms 초과 | 호스트 25 ms 초과 |", "|---|---|---|---|---|---|"]
    for row in left.to_dict("records"):
        ratio = "알 수 없음" if pd.isna(row["fg_left_ratio"]) else f"{row['fg_left_ratio']:.2f}"
        lines.append(f"| {row['run_id']} | {row['kind']} | {row['fg_during']} | {ratio} | {row['client_over_25ms']} | {row['host_over_25ms']} |")
    return lines + [""]


def reconcile_section(frame: pd.DataFrame) -> list[str]:
    """S3 보고 3절, results/S3_crosscheck.md의 수치와 대조한다."""
    by_run = frame.set_index("run_id")
    lines = ["## S3 보고 대조", "", "| 회차 | 지표 | S3 값 | S7 값 | 일치 |", "|---|---|---|---|---|"]
    matched = checked = 0
    for run_id, column, expected, digits in EXPECTED:
        if run_id not in by_run.index:
            continue
        if column not in by_run:
            continue
        value = by_run.loc[run_id, column]
        same = round(float(value), digits) == round(float(expected), digits)
        checked += 1
        matched += same
        lines.append(f"| {run_id} | `{column}` | {expected} | {round(float(value), digits)} | {'O' if same else 'X'} |")
    return lines + ["", f"일치 {matched} / {checked}", ""]


def markdown(frame: pd.DataFrame, skipped: list[tuple[str, str]]) -> str:
    lines = ["# 도구 검증", "", f"쓴 회차 {len(frame)}개, 뺀 회차 {len(skipped)}개. 회차 종류: " + ", ".join(f"{k} {v}" for k, v in frame["kind"].value_counts().items()) + ".", ""]
    if skipped:
        lines += ["뺀 회차: " + ", ".join(f"{name}({why})" for name, why in skipped), ""]
    for section in (rtt_section, loss_section, log_section, overhead_section, alignment_section, foreground_section, reconcile_section):
        lines += section(frame)
    return "\n".join(lines)
