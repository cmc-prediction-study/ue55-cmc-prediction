"""블록마다 그림 한 장. PNG와 SVG, 폭 16 cm, 글자 9 pt 이상, 맑은 고딕.
흑백 인쇄에서도 구분되게 계열은 표식 모양, 선 모양, 무늬로 나누고 색은 회색 단계만 쓴다."""
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

from . import conditions, h2  # noqa: E402

WIDTH_IN = 16 / 2.54
HEIGHT_IN = 9 / 2.54
DPI = 300
STYLES = [("o", "-", "0.0"), ("s", "--", "0.35"), ("^", ":", "0.5"), ("D", "-.", "0.2"), ("v", (0, (1, 1)), "0.4")]
HATCHES = ["", "///", "...", "xx"]
FILLS = ["0.25", "white", "white", "white"]
RC = {"font.family": "Malgun Gothic", "font.size": 10, "axes.titlesize": 10, "axes.labelsize": 10, "xtick.labelsize": 9,
      "ytick.labelsize": 9, "legend.fontsize": 9, "axes.unicode_minus": False, "axes.spines.top": False,
      "axes.spines.right": False, "axes.grid": True, "grid.color": "0.88", "grid.linewidth": 0.6, "axes.axisbelow": True,
      "lines.linewidth": 1.2, "svg.fonttype": "path"}


MODE = {"Pulse": "순간형", "Sustained": "유지형"}  # 범례 용어는 본문과 같게(S11 해석 11)
PAWN = {"baseline": "기준 폰", "cmc": "CMC"}
# 그림 C 범례: 입력 파일 이름(또는 옛 표의 패턴 이름)을 본문 용어로. 계열 순서와 표식은 그대로다.
INPUT_LABEL = {"irregular_s1": "불규칙", "rotate_240": "회전 240°/s", "straight": "직진",
               "irregular": "불규칙", "rotate": "회전", "stopgo": "멈춤·출발"}
HIGH_LABEL = "채운 표식: 높은 무리\n(실측 왕복이 약 한 프레임 큰 회차)"  # 두 줄. 한 줄이면 그림 위 범례가 그림 폭을 넘어 잘린다


def _high(frame: pd.DataFrame) -> np.ndarray:
    """회차의 높은 무리 표시(analyze.py가 넣는 rtt_high). 열이 없으면 모두 거짓이다."""
    if "rtt_high" not in frame:
        return np.zeros(len(frame), bool)
    return frame["rtt_high"].map(lambda value: value is True or value == 1 or str(value).lower() == "true").to_numpy(bool)


def _marks(ax, x, y, high: np.ndarray, marker: str, gray: str, label: str, ms: float = 6) -> None:
    """낮은 무리는 빈 표식, 높은 무리는 채운 표식(S11 승인 6)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ax.plot(x[~high], y[~high], marker, mfc="white", mec=gray, ms=ms, linestyle="", label=label)
    if high.any():
        ax.plot(x[high], y[high], marker, mfc=gray, mec=gray, ms=ms, linestyle="")


def _legend(ax, any_high: bool, fig=None) -> None:
    """fig를 주면 범례를 그림 위 바깥에 둔다(점이 많은 새 그림에서 자료를 가리지 않게, 그림 6과 같은 방식)."""
    handles, labels = ax.get_legend_handles_labels()
    if any_high:
        handles.append(Line2D([], [], marker="o", mfc="0.3", mec="0.3", linestyle=""))
        labels.append(HIGH_LABEL)
    if fig is None:
        ax.legend(handles, labels, frameon=False)
    else:
        fig.legend(handles, labels, frameon=False, loc="outside upper center", ncols=2)


def _save(fig, out: Path, name: str) -> None:
    """여백을 자르지 않는다. 파일 폭이 정확히 16 cm여야 넣을 때 글자 크기가 그대로다."""
    out.mkdir(parents=True, exist_ok=True)
    fig.savefig(out / f"{name}.png", dpi=DPI)
    fig.savefig(out / f"{name}.svg")
    plt.close(fig)


def _usable(frame: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    if any(column not in frame for column in columns):
        return frame.iloc[:0]
    return frame.dropna(subset=columns)


def figure_a(frame: pd.DataFrame, out: Path) -> bool:
    """설정 간격 대 실제 전송 간격. 회차는 점, 허용 기준별 평균은 선. 기준선 y = x."""
    data = _usable(conditions.in_block(frame, "A"), ["adj_interval_s", "gap_s_mean"])
    if data.empty:
        return False
    fig, ax = plt.subplots(figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
    levels = sorted(data["mpes_cm2"].unique())
    span = data["adj_interval_s"].max() - data["adj_interval_s"].min() or data["adj_interval_s"].max()
    for index, (mpes, group) in enumerate(data.groupby("mpes_cm2")):
        marker, line, gray = STYLES[index % len(STYLES)]
        dodge = (index - (len(levels) - 1) / 2) * span * 0.012  # 같은 설정 간격의 표식이 겹치지 않게 옆으로 민다.
        means = group.groupby("adj_interval_s")["gap_s_mean"].mean()
        ax.plot(means.index + dodge, means.values, linestyle=line, color=gray)
        ax.plot(group["adj_interval_s"] + dodge, group["gap_s_mean"], marker, mfc="white", mec=gray, ms=6, linestyle="",
                label=f"허용 기준 {mpes:g} cm² ({mpes ** 0.5:.2f} cm)")
    limit = [data["adj_interval_s"].min() * 0.9, data["adj_interval_s"].max() * 1.1]
    ax.plot(limit, limit, color="0.6", linewidth=0.8, linestyle=(0, (4, 3)), label="실제 = 설정")
    ax.set(xlabel="설정 보정 간격 (초)", ylabel="실제 보정 전송 간격 평균 (초)")
    ax.legend(frameon=False)
    _save(fig, out, "A_interval")
    return True


def figure_b(frame: pd.DataFrame, fit_frame: pd.DataFrame, out: Path) -> bool:
    """실측 왕복 지연 대 재실행 수(저장 이동 0개 재실행 포함, replay_mean_all). 맞춤에 쓴 회차를 모두 점으로 그린다(S11 결정 1).
    주입 방식별 표식, 맞춘 경우 맞춤선과 기울기, R². 높은 무리 회차는 채운 표식이다."""
    data = _usable(conditions.in_block(frame, "B"), ["rtt_ms"])
    if data.empty or not ({"replay_mean", "replay_mean_all"} & set(data.columns)):
        return False
    data = _usable(h2.with_replay_y(data), ["replay_y"])
    if data.empty:
        return False
    fig, ax = plt.subplots(figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
    for index, (mode, group) in enumerate(data.groupby("inject_mode")):
        marker, line, gray = STYLES[index % len(STYLES)]
        fit = fit_frame[(fit_frame["inject_mode"] == mode) & fit_frame["r2"].notna()]
        label = f"{MODE.get(mode, mode)} {len(group)}회차"
        if len(fit):
            row = fit.iloc[0]
            xs = np.array([group["rtt_ms"].min(), group["rtt_ms"].max()])
            ax.plot(xs, row["intercept"] + row["slope_per_100ms"] / 100 * xs, linestyle=line, color=gray)
            label += f": 실측 왕복 100 ms당 {row['slope_per_100ms']:.2f}개, R² {row['r2']:.4f}"
        _marks(ax, group["rtt_ms"], group["replay_y"], _high(group), marker, gray, label)
    ax.set(xlabel="실측 왕복 지연 (ms, ExactPing 시행 구간 중앙값)", ylabel="보정당 재실행 이동 수 (평균, 0개 포함)")
    ax.set_ylim(bottom=0)
    _legend(ax, _high(data).any())
    _save(fig, out, "B_replay")
    return True


def figure_c(frame: pd.DataFrame, out: Path) -> bool:
    """실제 손실률 대 보정 빈도. 패턴별 표식과 선. 오차 막대는 회차 표준편차."""
    data = _usable(conditions.in_block(frame, "C"), ["rpc_loss_pct", "corr_sent_per_min"])
    if data.empty:
        return False
    # 회전 입력은 속도마다 다른 계열이다. 입력 파일이 없는 표(옛 회차)는 패턴으로 묶는다.
    series = "input_file" if "input_file" in data and data["input_file"].fillna("").ne("").all() else "pattern"
    fig, ax = plt.subplots(figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
    for index, (pattern, group) in enumerate(data.groupby(series)):
        marker, line, gray = STYLES[index % len(STYLES)]
        stats = group.groupby("set_loss_pct").agg(x=("rpc_loss_pct", "mean"), y=("corr_sent_per_min", "mean"), e=("corr_sent_per_min", "std"))
        ax.errorbar(stats["x"], stats["y"], yerr=stats["e"].fillna(0), marker=marker, mfc="white", mec=gray, ms=6, color=gray,
                    linestyle=line, capsize=3, elinewidth=0.8, label=INPUT_LABEL.get(Path(str(pattern)).stem, f"{pattern}"))
    ax.set(xlabel="실제 RPC 손실률 (%)", ylabel="보낸 보정 (회/분)")
    ax.set_ylim(bottom=0)
    ax.legend(frameon=False)
    _save(fig, out, "C_loss")
    return True


def _pooled_hist(group: pd.DataFrame, last_bin: int) -> dict:
    """회차 합계. last_bin 이상은 마지막 칸에 모은다. 긴 간격을 그림 밖으로 버리지 않는다."""
    total = {}
    for text in group["gap_frames_hist"]:
        for frames, count in json.loads(text).items():
            key = min(int(frames), last_bin)
            total[key] = total.get(key, 0) + count
    return total


def figure_d(frame: pd.DataFrame, out: Path, last_bin: int = 10) -> bool:
    """호스트 프레임률별 전송 간격 분포(프레임 단위). 설정 왕복 지연마다 한 칸. 회차 합계의 비율."""
    data = _usable(conditions.in_block(frame, "D"), ["gap_frames_hist"])
    if data.empty:
        return False
    levels = sorted(data["set_rtt_ms"].unique())
    columns = min(2, len(levels))
    rows = math.ceil(len(levels) / columns)
    fig, axes = plt.subplots(rows, columns, figsize=(WIDTH_IN, HEIGHT_IN * (1 if rows == 1 else 0.75 * rows)), sharey=True, squeeze=False, layout="constrained")
    bins = np.arange(1, last_bin + 1)
    for ax, level in zip(axes.flat, levels):
        groups = list(data[data["set_rtt_ms"] == level].groupby("set_host_fps"))
        width = 0.8 / len(groups)
        for index, (fps, group) in enumerate(groups):
            total = _pooled_hist(group, last_bin)
            count = sum(total.values())
            shares = [total.get(int(b), 0) / count * 100 for b in bins]
            ax.bar(bins + (index - (len(groups) - 1) / 2) * width, shares, width * 0.92, facecolor=FILLS[index % len(FILLS)],
                   edgecolor="0.1", linewidth=0.6, hatch=HATCHES[index % len(HATCHES)], label=f"호스트 {fps:g} fps")
        ax.set_xticks(bins, [f"{t}+" if t == last_bin else str(t) for t in bins])
        ax.set(xlabel="직전 전송 뒤 호스트 프레임 수", title=f"설정 왕복 {level:g} ms")
        ax.grid(axis="x", visible=False)
    for ax in axes.flat[len(levels):]:
        ax.set_visible(False)
    for ax in axes[:, 0]:
        ax.set_ylabel("보정 간격 비율 (%)")
    # 범례는 그림 위에 한 줄로 둔다. 칸 안에 두면 큰 막대를 가린다.
    handles, labels = axes.flat[0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, loc="outside upper center", ncols=len(labels))
    _save(fig, out, "D_frames")
    return True


def figure_e(frame: pd.DataFrame, out: Path) -> bool:
    """실제 왕복 지연 대 반응 지연. 예측 방식별 표식. 기준선 y = x(왕복 지연만큼 늦음)."""
    data = _usable(conditions.in_block(frame, "E"), ["rtt_ms", "reaction_ms"])
    if data.empty:
        return False
    fig, ax = plt.subplots(figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
    for index, (predict, group) in enumerate(data.groupby("predict")):
        marker, _, gray = STYLES[index % len(STYLES)]
        ax.plot(group["rtt_ms"], group["reaction_ms"], marker, mfc="white", mec=gray, ms=6, linestyle="", label=PAWN.get(predict, predict))
    limit = [0, max(data["rtt_ms"].max(), data["reaction_ms"].max()) * 1.1]
    ax.plot(limit, limit, color="0.6", linewidth=0.8, linestyle=(0, (4, 3)), label="반응 지연 = 실측 왕복 지연")
    ax.set(xlabel="실측 왕복 지연 (ms, ExactPing 시행 구간 중앙값)", ylabel="반응 지연 (ms, 회차별 입력 시작의 중앙값)")
    ax.legend(frameon=False)
    _save(fig, out, "E_reaction")
    return True


def figure_b_post(frame: pd.DataFrame, pulses: pd.DataFrame | None, out: Path) -> bool:
    """H2 ②: 펄스(보정 묶음)마다 마지막 재실행 직후 오차. 가로축은 그 회차의 실측 왕복. 기준선은 허용 기준의 제곱근,
    오른쪽 축은 캡슐 반지름 대비. 범례의 괄호는 값이 있는 펄스/전체 펄스(재실행 이동 0개는 빈 값). 높은 무리 회차는 채운 표식."""
    if pulses is None or pulses.empty:
        return False
    columns = [column for column in ("rtt_ms", "set_rtt_ms", "mpes_cm2", "capsule_radius_cm", "rtt_high") if column in frame]
    data = pulses.join(frame.set_index("run_id")[columns], on="run_id")
    fig, ax = plt.subplots(figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
    for index, (level, group) in enumerate(data.groupby("set_rtt_ms")):
        marker, _, gray = STYLES[index % len(STYLES)]
        shown = group.dropna(subset=["post_error_cm"])
        _marks(ax, shown["rtt_ms"], shown["post_error_cm"], _high(shown), marker, gray, f"설정 왕복 {level:g} ms ({len(shown)}/{len(group)})", ms=5)
    mpes, radius = float(data["mpes_cm2"].iloc[0]), float(data["capsule_radius_cm"].iloc[0])
    ax.axhline(mpes ** 0.5, color="0.4", linewidth=0.8, linestyle=(0, (4, 3)), label=f"허용 기준 {mpes:g} cm² ({mpes ** 0.5:.2f} cm)")
    right = ax.secondary_yaxis("right", functions=(lambda cm: cm / radius, lambda ratio: ratio * radius))
    right.spines["right"].set_visible(True)
    right.set_ylabel(f"캡슐 반지름({radius:g} cm) 대비")
    ax.set(xlabel="실측 왕복 지연 (ms, ExactPing 시행 구간 중앙값)", ylabel="펄스별 마지막 재실행 직후 오차 (cm)")
    ax.set_ylim(bottom=0)
    _legend(ax, _high(data.dropna(subset=["post_error_cm"])).any(), fig)
    _save(fig, out, "B_post_error_last")
    return True


def figure_d_trip(frame: pd.DataFrame, out: Path) -> bool:
    """H4 ③: 보낸 보정의 대상 이동 송신 → 그 보정 수신(왕복 경로) − 실측 왕복. 가로축은 호스트 프레임 시간(S11 결정 3).
    설정 왕복 100·200 ms는 다른 계열이고(판정이 왕복별 순서), 회차는 점, 조건 평균은 선. 맞춤선은 그리지 않는다(등록하지 않은 검정)."""
    data = _usable(conditions.in_block(frame, "D"), ["trip_excess_ms", "set_host_fps"])
    if data.empty:
        return False
    data = data.assign(frame_ms=1000 / data["set_host_fps"])
    levels = sorted(data["set_rtt_ms"].unique())
    fig, ax = plt.subplots(figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
    for index, level in enumerate(levels):
        group = data[data["set_rtt_ms"] == level]
        marker, line, gray = STYLES[index % len(STYLES)]
        dodge = (index - (len(levels) - 1) / 2) * 0.4  # 같은 프레임 시간의 두 계열이 겹치지 않게 민다
        means = group.groupby("frame_ms")["trip_excess_ms"].mean()
        ax.plot(means.index + dodge, means.values, linestyle=line, color=gray, label=f"설정 왕복 {level:g} ms 조건 평균")
        _marks(ax, group["frame_ms"] + dodge, group["trip_excess_ms"], _high(group), marker, gray, f"설정 왕복 {level:g} ms 회차", ms=5)
    ticks = sorted(data["frame_ms"].unique())
    ax.set_xticks(ticks, [f"{t:.1f}\n({1000 / t:.0f} fps)" for t in ticks])
    ax.set(xlabel="호스트 프레임 시간 (ms)", ylabel="이동 송신→보정 수신 - 실측 왕복 (ms)")  # 맑은 고딕에 U+2212가 없어 ASCII 빼기를 쓴다
    _legend(ax, _high(data).any(), fig)
    _save(fig, out, "D_trip_excess")
    return True


def draw_all(frame: pd.DataFrame, fit_frame: pd.DataFrame, out: Path, pulses: pd.DataFrame | None = None) -> dict:
    with plt.rc_context(RC):
        return {"A": figure_a(frame, out), "B": figure_b(frame, fit_frame, out), "B_post": figure_b_post(frame, pulses, out),
                "C": figure_c(frame, out), "D": figure_d(frame, out), "D_trip": figure_d_trip(frame, out), "E": figure_e(frame, out)}
