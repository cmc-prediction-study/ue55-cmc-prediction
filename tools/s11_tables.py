"""S11 수치표: 설정 왕복별 실측 왕복, 블록별 핵심 지표, 반복 변동, 민감도(판정 아님), 예비 대 본 측정. analyze.py 뒤에 돌린다. 원자료는 읽기만 한다.
.venv/Scripts/python tools/s11_tables.py --main results/main --prelim results/main/prelim_same_code
쓰는 파일: <main>/rtt.csv, rtt.md, blocks.md, variation.csv, variation.md, sensitivity.md, prelim_vs_main.md. 지연은 따로 적지 않으면 왕복이다."""
import argparse
import json
import math
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

from analysis import conditions, h2, load, reuse  # noqa: E402
from s8_tables import METRICS as R_METRICS  # noqa: E402  예비 반복 확인(S8 f절, 수정본 1차 5.3절)과 같은 지표

FRAME_MS = 1000 / 60  # 블록 E 예상값의 "약 1프레임"(클라이언트 60 fps, docs/criteria.yaml:232-234)
REGISTERED = {60: (6, 7, 8), 45: (5, 6), 30: (3, 4)}  # H4-1의 프레임
INPUTS = ("straight", "rotate_240", "irregular_s1")
KINDS = (("decided", "corr_decided", "correction_decided"), ("forced", "corr_forced", "forced"), ("force_update", "corr_force_update", "force_client_update"))
PAIRS = {**{f"A_m{a}_{b}": f"A_m{c}_{b}" for a, c in (("025", "low"), ("3", "base"), ("25", "high")) for b in ("a005", "a01", "a02")},
         **{f"B_pulse_rtt{r}": f"B_rtt{r}" for r in (0, 50, 100, 200, 400)},
         **{f"C_l{loss}_straight": f"C_l{loss}_straight" for loss in (0, 2, 5)}, **{f"C_l{loss}_irr1": f"C_l{loss}_irregular" for loss in (0, 2, 5)},
         "C_rot_rot240": "C_l5_rotate",
         **{f"D_h{fps}_rtt{r}": f"D_h{fps}_rtt{r}" for fps in (30, 45, 60) for r in (100, 200)}, "D_h60_rtt100": "A_mbase_a01",
         "R_base": "A_mbase_a01",
         **{f"E_{pawn}_rtt{r}": f"E_{pawn}_rtt{r}" for pawn in ("baseline", "character") for r in (0, 50, 100, 200, 400)}}
NOTES = {"A": "예비 30초 1회, 본 측정 60초 5회. 횟수는 분당, 버림은 결정 대비로 맞췄다.",
         "B": "예비 순간형 −30 cm/s 30초 1회, 본 측정 −25 cm/s 60초 5회. 주입 크기가 달라 오차 크기는 바로 비교할 수 없다.",
         "C": "둘 다 60초. 예비 1회, 본 측정 5회. 회전은 예비 rot240 손실 5%만 짝이 있다.",
         "D": "예비 30초 1회, 본 측정 60초 5회. 60 fps·100 ms는 A_mbase_a01이다.",
         "E": "예비 30초 1회(입력 시작 10번), 본 측정 60초 5회(20번). 반응 지연은 중앙값(정의)과 평균(예비 그림 7)을 함께 적는다.",
         "R": "예비 R_base 60초 5회와 본 측정 A_mbase_a01 60초 5회. 설정과 길이가 같다."}
COMPARE = {"A": [("corr_decided_per_min", "결정/분"), ("corr_sent_per_min", "전송/분"), ("drop_ratio", "버림/결정"), ("gap_s_mean", "전송 간격 평균(초)"),
                 ("gap_s_min", "전송 간격 최소(초)"), ("error_max_cm", "누적 오차 최대(cm)")],
           "B": [("rtt_ms", "실측 왕복(ms)"), ("replay_mean_all", "재실행 수(0개 포함)"), ("post_error_last_cm_max", "마지막 재실행 직후 오차 최대(cm)"),
                 ("error_max_cm", "누적 오차 최대(cm)")],
           "C": [("rpc_loss_pct", "실제 손실(%)"), ("corr_decided_per_min", "결정/분"), ("corr_sent_per_min", "전송/분"), ("loss_events", "손실 사건"),
                 ("loss_linked_wide", "6 RPC 연결 손실")],
           "D": [("rtt_ms", "실측 왕복(ms)"), ("gap_frames_mean", "전송 간격(호스트 프레임)"), ("gap_s_mean", "전송 간격(초)"),
                 ("trip_excess_ms", "송신→수신 − 실측 왕복(ms)"), ("arrival_mean_ms", "결정→수신(ms)")],
           "E": [("rtt_ms", "실측 왕복(ms)"), ("reaction_ms", "반응 지연 중앙(ms)"), ("reaction_mean_ms", "반응 지연 평균(ms)"), ("reaction_low_ms", "첫 이동 중앙(ms)")],
           "R": [("corr_decided_per_min", "결정/분"), ("corr_sent_per_min", "전송/분"), ("gap_s_mean", "전송 간격(초)"), ("replay_mean_all", "재실행 수"),
                 ("error_max_cm", "누적 오차 최대(cm)"), ("rtt_ms", "실측 왕복(ms)")]}
VARIATION = {"A": [("corr_decided_per_min", "결정/분"), ("corr_sent_per_min", "전송/분"), ("corr_dropped", "버림"), ("gap_s_mean", "전송 간격 평균(초)"),
                   ("arrival_mean_ms", "결정→수신(ms)"), ("error_max_cm", "누적 오차 최대(cm)")],
             "B": [("rtt_ms", "실측 왕복(ms)"), ("replay_mean_all", "재실행 수(0개 포함)"), ("post_error_last_cm_max", "마지막 재실행 직후 오차 최대(cm)"),
                   ("arrival_mean_ms", "결정→수신(ms)"), ("error_max_cm", "누적 오차 최대(cm)")],
             "C": [("rpc_loss_pct", "실제 손실(%)"), ("corr_decided", "보정 결정"), ("corr_sent_per_min", "전송/분"), ("loss_events", "손실 사건"),
                   ("loss_linked_wide", "6 RPC 연결 손실")],
             "D": [("rtt_ms", "실측 왕복(ms)"), ("gap_frames_mean", "전송 간격(호스트 프레임)"), ("gap_s_mean", "전송 간격(초)"),
                   ("trip_excess_ms", "송신→수신 − 실측 왕복(ms)"), ("arrival_mean_ms", "결정→수신(ms)")],
             "E": [("rtt_ms", "실측 왕복(ms)"), ("reaction_ms", "반응 지연 중앙(ms)")]}


def number(value, digits: int = 2) -> str:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return "" if value is None else str(value)
    return "" if math.isnan(value) else f"{value:.{digits}f}"


def spread(values, digits: int = 2) -> str:
    """평균 ± 표준편차(n−1) (최소~최대). 한 회차면 값만."""
    values = pd.Series(values, dtype=float).dropna()
    if values.empty:
        return ""
    if len(values) == 1:
        return number(values.iloc[0], digits)
    return f"{values.mean():.{digits}f} ± {values.std(ddof=1):.{digits}f} ({values.min():.{digits}f}~{values.max():.{digits}f})"


def sig(value) -> str:
    """큰 값(횟수, ms)은 소수 1자리, 작은 값(초, cm)은 소수 4자리."""
    return number(value, 1 if abs(float(value)) >= 100 else 4)


def cv(values) -> float:
    """변동계수(%) = 표준편차(n−1) / |평균| × 100. 평균이 0이거나 회차가 하나면 값이 없다."""
    values = pd.Series(values, dtype=float).dropna()
    return float(values.std(ddof=1) / abs(values.mean()) * 100) if len(values) > 1 and values.mean() != 0 else math.nan


def table(head: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows], ""]


def flag(frame: pd.DataFrame) -> pd.Series:
    """analyze.py가 per_run.csv에 넣은 높은 무리 표시(rtt_high)."""
    if "rtt_high" not in frame:
        return pd.Series(False, index=frame.index)
    return frame["rtt_high"].map(lambda value: value is True or value == 1 or str(value).lower() == "true").astype(bool)


def derived(frame: pd.DataFrame) -> pd.DataFrame:
    """비교용 파생 열. 시행 길이가 달라도 뜻이 같은 값만."""
    out = frame.copy()
    if {"corr_dropped", "corr_decided"} <= set(out.columns):
        out["drop_ratio"] = out["corr_dropped"] / out["corr_decided"].where(out["corr_decided"] > 0)
    return out


def ordered(data: pd.DataFrame, *keys: str) -> list:
    return sorted(data.groupby("condition_id"), key=lambda item: tuple(item[1][key].iloc[0] for key in keys))


def histogram(part: pd.DataFrame) -> dict[int, int]:
    total = {}
    for text in part["gap_frames_hist"].dropna():
        for key, value in json.loads(text).items():
            total[int(key)] = total.get(int(key), 0) + value
    return total


def rtt_section(frame: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    data = frame.dropna(subset=["rtt_ms"]).assign(high=lambda part: flag(part))
    rows = []
    for (rtt, fps), part in data.groupby(["set_rtt_ms", "set_host_fps"]):
        high, low = part[part["high"]], part[~part["high"]]
        rows.append({"set_rtt_ms": rtt, "set_host_fps": fps, "runs": len(part), "median_ms": part["rtt_ms"].median(), "min_ms": part["rtt_ms"].min(),
                     "max_ms": part["rtt_ms"].max(), "median_minus_set_ms": part["rtt_ms"].median() - rtt, "high_runs": len(high),
                     "high_share": len(high) / len(part), "low_median_ms": low["rtt_ms"].median(),
                     "high_median_ms": high["rtt_ms"].median() if len(high) else math.nan})
    out = pd.DataFrame(rows)
    base = data[data["set_host_fps"] == 60]
    lines = ["# 설정 왕복별 실측 왕복", "",
             "왕복이다. 회차 값은 클라이언트 `ExactPing`의 시행 구간 중앙값(`rtt_ms`, 판정의 x축)이다. 설정 왕복 R은 서버·클라이언트에 편도 R/2씩 걸었다. "
             "한 프레임 큰 회차(높은 무리) = 같은 (설정 왕복, 호스트 fps) 안 최솟값보다 8 ms 넘게 큰 회차(S8·S10과 같은 규칙, `per_run.csv`의 `rtt_high`). 판정에는 쓰지 않는다.", ""]
    lines += table(["설정 왕복(ms)", "호스트 fps", "회차", "중앙(ms)", "최소~최대(ms)", "중앙 − 설정(ms)", "높은 무리", "비율", "낮은 무리 중앙(ms)", "높은 무리 중앙(ms)"],
                   [[f"{r.set_rtt_ms:g}", f"{r.set_host_fps:g}", r.runs, number(r.median_ms, 1), f"{r.min_ms:.1f}~{r.max_ms:.1f}", f"{r.median_minus_set_ms:+.1f}",
                     r.high_runs, f"{r.high_share:.0%}", number(r.low_median_ms, 1), number(r.high_median_ms, 1)] for r in out.itertuples()])
    lines += [f"호스트 60 fps 회차 {len(base)}개 중 높은 무리 {int(base['high'].sum())}개({base['high'].mean():.1%}).", ""]
    return out, lines


def h1_section(frame: pd.DataFrame) -> list[str]:
    """H1 ①②④는 전 블록이다. 블록 태그마다 나눠 적는다(A_mbase_a01은 A와 D 양쪽에 든다). H1 ④는 보정 종류별로 나누고 판정은 합계다(S11 승인 3)."""
    rows, kinds = [], []
    for tag in ("A", "B", "C", "D", "E"):
        part = conditions.in_block(frame, tag).dropna(subset=["judge_rows"])
        if part.empty:
            continue
        skipped, judged = part["skipped_after_correction"].sum(), part["judged_after_correction"].sum()
        rows.append([tag, len(part), int(part["judge_rows"].sum()), int(part["corr_decided"].sum()), int(part["below_mpes_corrections"].sum()),
                     int(part["good_above_mpes"].sum()), int(part["corr_sent"].sum()), int(part["gap_le_threshold"].sum()), int(part["corr_large"].sum()),
                     f"{int(skipped)}/{int(skipped + judged)}"])
        kinds.append([tag] + [f"{int(part[column].sum())}; {int(part[f'skipped_after_{name}'].sum())}/{int(part[f'skipped_after_{name}'].sum() + part[f'judged_after_{name}'].sum())}"
                              for name, column, _ in KINDS])
    cmc = frame.dropna(subset=["judge_rows"])
    total = [f"합(중복 없이 {len(cmc)}회차)"] + [f"{int(cmc[column].sum())}; {int(cmc[f'skipped_after_{name}'].sum())}/{int(cmc[f'skipped_after_{name}'].sum() + cmc[f'judged_after_{name}'].sum())}"
                                                   for name, column, _ in KINDS]
    return ["## H1 전 블록", "", "CMC 회차의 시행 구간 합. 같은 프레임 건너뜀 = 보정 뒤 같은 프레임 판정 중 건너뜀/전체.", ""] + \
        table(["블록", "회차", "NewMove 판정", "보정 결정", "기준 이하 결정", "기준 초과 정상", "보낸 보정", "임계 이하 간격", "`corr_large`", "같은 프레임 건너뜀"], rows) + \
        ["보정 종류별(결정 수; 그 종류가 그 프레임의 첫 보정일 때 뒤 판정 중 건너뜀/전체). 판정(H1-4)은 세 종류의 합이다. 세 종류 모두 "
         "`CharacterMovementComponent.cpp:10144`의 같은 보정 가지로 들어가 `10196`에서 `LastUpdateTime`을 갱신한다.", ""] + \
        table(["블록", "correction_decided", "forced", "force_client_update"], kinds + [total])


def block_a(frame: pd.DataFrame, root: Path) -> list[str]:
    rows = []
    for cid, part in ordered(conditions.in_block(frame, "A"), "mpes_cm2", "adj_interval_s"):
        decided, good = [], []
        for name in part["run_id"]:
            judge = load.Run(root / name).trial("host_srv_judge")
            decided += judge.loc[(judge["result"] == "correction_decided") & (judge["mode_mismatch"] == 0), "loc_diff_cm"].tolist()
            good += judge.loc[judge["result"] == "good", "loc_diff_cm"].tolist()
        mpes, radius = part["mpes_cm2"].iloc[0], part["capsule_radius_cm"].iloc[0]
        rows.append([f"`{cid}`", f"{mpes:g} ({mpes ** 0.5:.2f})", f"{part['adj_interval_s'].iloc[0]:g}", len(part), spread(part["corr_decided_per_min"], 1),
                     spread(part["corr_sent_per_min"], 1), spread(part["corr_dropped"] / part["corr_decided"], 3), spread(part["gap_s_mean"], 4),
                     number(part["gap_s_min"].min(), 4), number(min(decided), 3) if decided else "", number(max(good), 3) if good else "",
                     number(part["error_max_cm"].max()), number(part["error_max_cm"].max() / radius, 3)])
    return ["## 블록 A (H1)", "", "유지형 −30 cm/s, 설정 왕복 100 ms, 60초, 5회. 값은 회차 평균 ± 표준편차 (최소~최대). 결정 최소 = 모드가 같은 보정 결정의 오차 최소, "
            "정상 최대 = 정상 판정의 오차 최대(5회 전체, 허용 기준의 제곱근과 비교). 누적 오차는 처리된 NewMove의 보고 위치와 서버 위치 차이다.", ""] + \
        table(["조건", "허용 기준 cm² (cm)", "간격(초)", "회차", "결정/분", "전송/분", "버림/결정", "전송 간격 평균(초)", "최소(초)", "결정 최소(cm)", "정상 최대(cm)",
               "누적 오차 최대(cm)", "캡슐 반지름 대비"], rows)


def block_b(frame: pd.DataFrame, pulses: pd.DataFrame, fit_frame: pd.DataFrame) -> list[str]:
    data, rows = conditions.in_block(frame, "B"), []
    for cid, part in ordered(data, "set_rtt_ms"):
        mine = pulses[pulses["run_id"].isin(part["run_id"])] if len(pulses) else pulses
        values = mine["post_error_cm"].dropna() if len(mine) else pd.Series(dtype=float)
        matched = int(mine.groupby("run_id")["pulse"].apply(lambda s: sorted(s) == [1, 2, 3, 4]).sum()) if len(mine) else 0
        radius = part["capsule_radius_cm"].iloc[0]
        rows.append([f"`{cid}`", len(part), int(flag(part).sum()), spread(part["rtt_ms"], 1), spread(part["replay_mean_all"]), spread(part["replay_mean"]),
                     number(part["replay_max"].max(), 0), f"{matched}/{len(part)}", f"{len(values)}/{len(mine)}", number(values.max(), 3) if len(values) else "",
                     number(values.max() / radius, 4) if len(values) else "", number(values.median(), 3) if len(values) else "",
                     number(part["post_error_cm_median"].median(), 3), number(part["error_max_cm"].max()), number(part["error_max_cm"].max() / radius, 3),
                     int(part["corr_large"].sum())])
    lines = ["## 블록 B (H2)", "", "순간형 −25 cm/s(0.5초, 5초마다 4번), 60초, 5회. 재실행 수(0개 포함) = 저장 이동 0개 재실행을 넣은 평균(H2-1의 y). "
             "묶음=펄스 = 묶음 4개가 펄스 1~4에 하나씩 맞은 회차. 마지막 = 펄스마다 끝 보정의 재실행 직후 오차(값이 있는 펄스/전체).", ""]
    lines += table(["조건", "회차", "높은 무리", "실측 왕복(ms)", "재실행 수(0개 포함)", "재실행 수(남은 것)", "최대", "묶음=펄스", "마지막 값", "마지막 최대(cm)",
                    "캡슐 반지름 대비", "마지막 중앙(cm)", "모든 재실행 직후 오차 중앙(cm)", "누적 오차 최대(cm)", "캡슐 반지름 대비", "`corr_large`"], rows)
    fit = fit_frame[fit_frame["r2"].notna()]
    lines += ["판정(H2-1)의 직선 맞춤은 `fits.csv`(x = 회차별 실측 왕복, y = 재실행 수(0개 포함), 모든 회차)다. 다른 맞춤은 `sensitivity.md`(판정 아님)에만 둔다.", ""]
    return lines + table(["주입", "설정 왕복 수준", "회차", "기울기(개/실측 왕복 100 ms)", "절편(개)", "R²"],
                         [[r.inject_mode, r.levels, r.n, number(r.slope_per_100ms, 3), number(r.intercept, 3), number(r.r2, 4)] for r in fit.itertuples()])


def link_table(frame: pd.DataFrame) -> list[str]:
    """그림 5 옆 표: 손실 뒤 6 RPC 안에 보정으로 이어진 비율(H3 ②의 지표, 5회 합). 판정은 손실 5%만이다(S11 승인 5)."""
    data, rows = conditions.in_block(frame, "C"), []
    for name in INPUTS:
        cells = []
        for loss in (0, 2, 5):
            part = data[(data["input_file"] == name) & (data["set_loss_pct"] == loss)]
            linked, events = int(part["loss_linked_wide"].sum()), int(part["loss_events"].sum())
            cells.append(f"{linked}/{events} = {linked / events:.4f}" if events else f"{linked}/0 (손실 없음)")
        rows.append([f"`{name}`"] + cells)
    return ["### 손실 뒤 6 RPC 안에 보정으로 이어진 비율", "", "칸 = 보정으로 이어진 손실 사건/손실 사건(5회 합). 판정 H3-2a, b는 손실 5% 열의 차이다.", ""] + \
        table(["입력", "손실 0%", "손실 2%", "손실 5%"], rows)


def fisher_table(frame: pd.DataFrame, judgment: pd.DataFrame) -> list[str]:
    """판정 H3-3a, b의 Fisher 2×2 표(불규칙 손실 5%, 5회 합)와 p(S11 승인 5). p는 판정표의 H3-3b 값 그대로다."""
    part = conditions.in_block(frame, "C")
    part = part[(part["input_file"] == "irregular_s1") & (part["set_loss_pct"] == 5)].dropna(subset=["rpcs"])
    a, linked = int(part["loss_linked_wide_changing"].sum()), int(part["loss_linked_wide"].sum())
    changing, frames = int(part["speed_frames_changing"].sum()), int(part["speed_frames"].sum())
    found = judgment[judgment["id"] == "H3-3b"]
    p = float(found["value"].iloc[0]) if len(found) else math.nan
    rows = [["연결된 손실 사건", a, linked - a, linked], ["그 밖 시행 프레임", changing - a, frames - changing - (linked - a), frames - linked],
            ["합", changing, frames - changing, frames]]
    return ["### H3 ③ Fisher 2×2 표(불규칙 손실 5%, 5회 합)", "", f"속도 변화 = 다음 프레임까지 클라이언트 속도(XY) 변화 > 1 cm/s. 단측(큼) p = {p:.4g}(판정표 H3-3b). "
            f"연결 중 변화 비율 {a}/{linked}, 시행 프레임 중 변화 비율 {changing}/{frames}.", ""] + table(["", "속도 변화", "변화 없음", "합"], rows)


def block_c(frame: pd.DataFrame, condition_frame: pd.DataFrame, judgment: pd.DataFrame) -> list[str]:
    pooled, rows = condition_frame.set_index("condition"), []
    for cid, part in ordered(conditions.in_block(frame, "C"), "input_file", "set_loss_pct"):
        p = pooled.loc[cid] if cid in pooled.index else pd.Series(dtype=float)
        fisher = p.get("h3_speed_fisher_p", math.nan)
        rows.append([f"`{cid}`", part["input_file"].iloc[0], f"{part['set_loss_pct'].iloc[0]:g}", len(part), spread(part["rpc_loss_pct"]),
                     int(part["loss_events"].sum()), int(part["loss_events_multi"].sum()), int(part["corr_decided"].sum()), int(part["corr_forced"].sum()),
                     spread(part["corr_sent_per_min"], 1), int(part["loss_linked_wide"].sum()), number(p.get("h3_link_ratio", math.nan), 4),
                     number(p.get("h3_speed_share", math.nan), 3), number(p.get("h3_speed_frames_share", math.nan), 3), number(p.get("h3_speed_excess", math.nan), 3),
                     "" if pd.isna(fisher) else f"{fisher:.3g}", number(part["error_max_cm"].max()), number(part["error_max_cm"].max() / part["capsule_radius_cm"].iloc[0], 3),
                     int(part["corr_large"].sum())])
    return ["## 블록 C (H3)", "", "주입 없음, 설정 왕복 100 ms, 60초, 5회. 손실은 클라이언트 송신에만. 연결 = 보정 사건 첫 판정과 직전 손실 끝 사이 6 RPC 이하(사건 단위). "
            "속도 변화 비율은 5회 합(판정과 같은 계산, `per_condition.csv`).", ""] + \
        table(["조건", "입력", "손실 설정(%)", "회차", "실제 손실(%)", "손실 사건", "연속 손실", "보정 결정", "forced", "전송/분", "연결된 손실", "연결 비율", "연결 중 속도 변화",
               "전체 프레임 속도 변화", "차", "Fisher p", "누적 오차 최대(cm)", "캡슐 반지름 대비", "`corr_large`"], rows) + link_table(frame) + fisher_table(frame, judgment)


def block_d(frame: pd.DataFrame) -> list[str]:
    rows = []
    for cid, part in sorted(conditions.in_block(frame, "D").groupby("condition_id"), key=lambda item: (-item[1]["set_host_fps"].iloc[0], item[1]["set_rtt_ms"].iloc[0])):
        fps, total = int(part["set_host_fps"].iloc[0]), histogram(part)
        count, wanted = sum(total.values()), REGISTERED.get(int(part["set_host_fps"].iloc[0]))  # 등록 프레임이 없는 fps(예비 20 fps)는 빈칸
        top = " ".join(f"{k}:{v / count:.1%}" for k, v in sorted(total.items(), key=lambda kv: -kv[1])[:4])
        rows.append([f"`{cid}`", fps, f"{part['set_rtt_ms'].iloc[0]:g}", len(part), int(flag(part).sum()), spread(part["rtt_ms"], 1), count, top,
                     f"{sum(total.get(k, 0) for k in wanted) / count:.2%}" if wanted else "", sum(v for k, v in total.items() if k < min(wanted)) if wanted else "",
                     spread(part["gap_s_mean"], 4), number(part["gap_s_min"].min(), 4), spread(part["trip_mean_ms"], 1), spread(part["trip_excess_ms"]),
                     spread(part["trip_excess_frames"], 3), spread(part["arrival_mean_ms"], 1), spread(part["corr_sent_per_min"], 1)])
    return ["## 블록 D (H4)", "", "유지형 −30 cm/s, 60초, 5회, 클라이언트 60 fps. 간격 분포는 5회 합. 등록 프레임 = H4-1의 프레임(60: 6·7·8, 45: 5·6, 30: 3·4). "
            "송신→수신 = 보낸 보정의 대상 이동을 클라이언트가 보낸 때부터 그 보정을 받은 때까지(왕복 경로). 결정→수신 = 서버 결정부터 클라이언트 수신까지(서버→클라이언트 편도 구간).", ""] + \
        table(["조건", "호스트 fps", "설정 왕복(ms)", "회차", "높은 무리", "실측 왕복(ms)", "간격 수", "간격 분포 상위(프레임:비율)", "등록 프레임 비율", "등록 프레임보다 짧은 간격",
               "간격 평균(초)", "최소(초)", "송신→수신(ms)", "− 실측 왕복(ms)", "(호스트 프레임)", "결정→수신(ms)", "전송/분"], rows)


def block_e(frame: pd.DataFrame) -> list[str]:
    rows = []
    for cid, part in ordered(conditions.in_block(frame, "E"), "predict", "set_rtt_ms"):
        baseline = part["predict"].iloc[0] == "baseline"
        expected = part["rtt_ms"] + FRAME_MS if baseline else pd.Series(FRAME_MS, index=part.index)
        rows.append([f"`{cid}`", "기준 폰" if baseline else "CMC", f"{part['set_rtt_ms'].iloc[0]:g}", len(part), spread(part["rtt_ms"], 1),
                     " ".join(str(int(v)) for v in part["reaction_onsets"]), int(part["reaction_missing"].sum()), spread(part["reaction_ms"], 1),
                     spread(part["reaction_ms"] - expected, 1), spread(part["reaction_frames"]), spread(part["reaction_low_ms"]), spread(part["reaction_mean_ms"], 1)])
    return ["## 블록 E (판정 아님)", "", "정지 1초·직진 2초 입력, 60초, 5회. 반응 지연 = 입력 시작부터 화면 위치(`cli_pose`)가 1 cm 넘게 움직인 프레임까지, 회차마다 입력 시작들의 중앙값(정의, S11-fix). "
            "입력 시작 n = 회차별 입력 시작 횟수. 예상 = 기준 폰 실측 왕복 + 약 1프레임(16.7 ms), CMC 약 1프레임(`docs/criteria.yaml:232-234`). 평균 방식은 예비 측정 그림 7과 같은 통계다.", ""] + \
        table(["조건", "폰", "설정 왕복(ms)", "회차", "실측 왕복(ms)", "입력 시작 n(회차별)", "안 움직임", "반응 지연 중앙(ms)", "− 예상(ms)", "(프레임)", "첫 이동 0.1 cm(ms)", "평균 방식(ms)"], rows)


def anomaly_section(frame: pd.DataFrame) -> list[str]:
    """호스트 프레임이 50 ms를 넘은 60·45 fps 회차의 보정 수를 같은 조건의 다른 회차와 비교한다(S11 승인 8). 다시 측정 규칙(3개 초과)에는 걸리지 않은 회차다."""
    slow = frame[(frame["host_frame_max_ms"] > 50) & (frame["set_host_fps"] >= 45)]
    lines = ["## 이상 사건", ""]
    for row in slow.to_dict("records"):
        others = frame[(frame["condition_id"] == row["condition_id"]) & (frame["run_id"] != row["run_id"])]
        parts = []
        for column, label in (("corr_decided", "보정 결정"), ("corr_sent", "보낸 보정"), ("corr_dropped", "버린 보정")):
            if pd.isna(row.get(column)) or others[column].dropna().empty:
                continue
            low, high = others[column].min(), others[column].max()
            parts.append(f"{label} {row[column]:.0f}(다른 {len(others)}회차 {low:.0f}~{high:.0f}, 평균 {others[column].mean():.1f}, {'범위 안' if low <= row[column] <= high else '범위 밖'})")
        lines.append(f"- `{row['run_id']}`(호스트 최대 프레임 {row['host_frame_max_ms']:.1f} ms, 50 ms 초과 {int(row['host_over_50ms'])}개): " + (", ".join(parts) or "보정 없음"))
    return lines + ([""] if len(slow) else ["없음.", ""])


def variation_section(frame: pd.DataFrame, prelim: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """반복 변동(S11 승인 7): 조건별 평균, 최소~최대, 변동계수. 예비 반복 확인(R_base 5회, 수정본 1차 5.3절)과 같은 조건(A_mbase_a01)을 나란히 둔다."""
    rows = []
    for block, metrics in VARIATION.items():
        for cid, part in sorted(conditions.in_block(frame, block).groupby("condition_id")):
            for column, label in metrics:
                values = part[column].dropna() if column in part else pd.Series(dtype=float)
                if values.empty:
                    continue
                rows.append({"block": block, "condition_id": cid, "metric": column, "label": label, "n": len(values), "mean": values.mean(),
                             "min": values.min(), "max": values.max(), "cv_pct": cv(values)})
    out = pd.DataFrame(rows)
    lines = ["# 반복 변동", "", "본 측정 조건마다 5회. 변동계수 = 표준편차(n−1) / |평균| × 100. 평균이 0이면 비운다. 블록 A·D의 공통 조건 `A_mbase_a01`은 A와 D 양쪽에 나온다.", ""]
    base, now = prelim[prelim["condition_id"] == "R_base"], frame[frame["condition_id"] == "A_mbase_a01"]
    compare = [[label, number(base[column].mean(), 4), number(cv(base[column]), 2), number(now[column].mean(), 4), number(cv(now[column]), 2),
                f"{now[column].min():.4f}~{now[column].max():.4f}"] for column, label in R_METRICS if column in base and column in now and now[column].notna().any()]
    lines += ["## 예비 반복 확인과 같은 조건", "", f"예비 `R_base`(60초 {len(base)}회, 높은 무리 {int(flag(base).sum())}) 대 본 측정 `A_mbase_a01`(60초 {len(now)}회, "
              f"높은 무리 {int(flag(now).sum())}). 지표는 S8 반복 표(`tools/s8_tables.py` `METRICS`)와 같다. 왕복 지연은 왕복이고, 도착 지연은 결정→수신(서버→클라이언트 편도 구간)이다.", ""]
    lines += table(["지표", "예비 평균", "예비 변동계수(%)", "본 평균", "본 변동계수(%)", "본 최소~최대"], compare)
    for block in VARIATION:
        part = out[out["block"] == block]
        lines += [f"## 블록 {block}", ""] + table(["조건", "지표", "n", "평균", "최소~최대", "변동계수(%)"],
                                                [[f"`{r.condition_id}`", r.label, r.n, sig(r.mean), f"{sig(r.min)}~{sig(r.max)}", number(r.cv_pct, 2)] for r in part.itertuples()])
    return out, lines


def sensitivity_section(frame: pd.DataFrame) -> list[str]:
    """판정 밖의 맞춤. 높은 무리를 뺀 맞춤(S11 승인 6)과, 예비 S8 표에 있던 설정 x축·0개 재실행 뺀 맞춤. 회차 고르기는 H2-1과 같다(블록 B 순간형)."""
    data = conditions.in_block(frame, "B")
    data = h2.with_replay_y(data[data["inject_mode"] == "Pulse"]).dropna(subset=["replay_y"])
    high = flag(data)

    def row(label: str, part: pd.DataFrame, x: str, y: str) -> list:
        part = part.dropna(subset=[x, y])
        if part["set_rtt_ms"].nunique() < 3:
            return [label, len(part), part["set_rtt_ms"].nunique(), "", "", ""]
        fit = h2.fit_line(part[x], part[y])
        return [label, len(part), part["set_rtt_ms"].nunique(), number(fit["slope_per_100ms"], 3), number(fit["intercept"], 3), number(fit["r2"], 4)]

    rows = [row("모든 회차, x = 실측 왕복(판정 H2-1과 같음)", data, "rtt_ms", "replay_y"),
            row("높은 무리 뺌, x = 실측 왕복", data[~high], "rtt_ms", "replay_y"),
            row("모든 회차, x = 설정 왕복", data, "set_rtt_ms", "replay_y"),
            row("저장 이동 0개 재실행 뺌(replay_mean), x = 실측 왕복", data, "rtt_ms", "replay_mean")]
    names = ", ".join(f"`{name}`" for name in data.loc[high, "run_id"])
    return ["# 민감도(판정 아님)", "", "판정(H2-1)은 첫 행(모든 회차, x = 회차별 실측 왕복)이다. 나머지 행은 판정에 쓰지 않는다. "
            "높은 무리 = 실측 왕복이 같은 (설정 왕복, 호스트 fps) 안 최솟값보다 8 ms 넘게 큰 회차(약 한 프레임 큰 회차, S8·S10과 같은 규칙). 지연은 왕복이다.", ""] + \
        table(["맞춤", "회차", "설정 왕복 수준", "기울기(개/왕복 100 ms)", "절편(개)", "R²"], rows) + [f"블록 B 높은 무리 회차({int(high.sum())}): {names or '없음'}", ""]


def criteria_section(main: pd.DataFrame, prelim: pd.DataFrame) -> list[str]:
    merged = main.merge(prelim, on="id", suffixes=("", "_pre"))
    rows = [[r["id"], f"{r['value_pre']:.4g} ({r['status_pre']}, {int(r['n_runs_pre'])}회차)" if not pd.isna(r["value_pre"]) else f"({r['status_pre']})",
             f"{r['value']:.4g} ({r['status']}, {int(r['n_runs'])}회차)" if not pd.isna(r["value"]) else f"({r['status']})",
             "같음" if (r["status"] == "통과") == (r["status_pre"] == "통과") else "**다름**"] for r in merged.to_dict("records")]
    return ["## 판정 20항목", "", "예비 값은 판정이 아니다(대부분 조건당 1회차, B는 −30 cm/s 30초). 마지막 칸은 기준을 넘는지가 예비와 본 측정에서 같은지다.", ""] + \
        table(["항목", "예비(S11 코드로 다시 계산)", "본 측정", "기준과의 관계"], rows)


def rtt_compare(prelim: pd.DataFrame, main: pd.DataFrame) -> list[str]:
    rows = []
    for level in sorted(set(main["set_rtt_ms"])):
        a, b = prelim[prelim["set_rtt_ms"] == level]["rtt_ms"], main[main["set_rtt_ms"] == level]["rtt_ms"]
        a60, b60 = prelim[(prelim["set_rtt_ms"] == level) & (prelim["set_host_fps"] == 60)], main[(main["set_rtt_ms"] == level) & (main["set_host_fps"] == 60)]
        rows.append([f"{level:g}", f"{a.median():.1f} ({len(a)})", f"{b.median():.1f} ({len(b)})", f"{a60['rtt_ms'].median():.1f} ({len(a60)})",
                     f"{b60['rtt_ms'].median():.1f} ({len(b60)})"])
    pre60, main60 = prelim[prelim["set_host_fps"] == 60], main[main["set_host_fps"] == 60]
    return ["## 실측 왕복", "", "중앙값(회차 수). 예비 전체는 수정본 1차 표 9와 같은 묶음(59회차, 호스트 20~60 fps).", ""] + \
        table(["설정 왕복(ms)", "예비 전체", "본 측정 전체", "예비 60 fps", "본 측정 60 fps"], rows) + \
        [f"호스트 60 fps 높은 무리: 예비 {int(flag(pre60).sum())}/{len(pre60)}, 본 측정 {int(flag(main60).sum())}/{len(main60)}(같은 규칙, 각 분석 묶음 안에서 셈).", ""]


def pair_section(main: pd.DataFrame, prelim: pd.DataFrame) -> list[str]:
    main, prelim, lines = derived(main), derived(prelim), []
    for block, metrics in COMPARE.items():
        rows = []
        for pre_id, main_id in PAIRS.items():
            if ("R" if pre_id.startswith("R_") else pre_id[0]) != block:
                continue
            pre, now = prelim[prelim["condition_id"] == pre_id], main[main["condition_id"] == main_id]
            for column, label in metrics:
                if pre.empty or now.empty or column not in pre or column not in now:
                    continue
                a, b = pre[column].dropna(), now[column].dropna()
                if a.empty or b.empty:
                    continue
                rows.append([f"`{pre_id}` → `{main_id}`", label, spread(a, 3), spread(b, 3), f"{b.mean() - a.mean():+.3f}", "O" if b.min() <= a.mean() <= b.max() else "X"])
        lines += [f"## {block}", "", NOTES[block], ""] + table(["예비 → 본", "지표", "예비", "본 측정", "본 − 예비(평균)", "예비 평균이 본 측정 범위 안"], rows)
    return lines


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, default=REPO / "results" / "main")
    parser.add_argument("--prelim", type=Path, default=REPO / "results" / "main" / "prelim_same_code")
    parser.add_argument("--root", type=Path, default=REPO / "Runs")
    args = parser.parse_args()
    reuse.use_root(args.root.resolve())
    frame = pd.read_csv(args.main / "per_run.csv")
    frame = frame[frame["kind"] == "measure"].copy()
    pulses = pd.read_csv(args.main / "pulses.csv", dtype={"pending_ts": str}) if (args.main / "pulses.csv").exists() else pd.DataFrame()
    condition_frame = pd.read_csv(args.main / "per_condition.csv")
    prelim_all = pd.read_csv(args.prelim / "per_run.csv")  # 59회차(확인 회차 1 포함). 수정본 1차 표 9와 같은 묶음
    prelim = prelim_all[prelim_all["kind"] == "measure"].copy()
    rtt, lines = rtt_section(frame)
    rtt.to_csv(args.main / "rtt.csv", index=False, encoding="utf-8")
    (args.main / "rtt.md").write_text("\n".join(lines), encoding="utf-8")
    blocks = ["# 블록별 핵심 지표", "", f"본 측정 {len(frame)}회차. 지연은 따로 적지 않으면 왕복이다. 위치 오차는 캡슐 반지름 대비를 함께 적는다. 판정은 `judgment.md`다.", ""]
    judgment = pd.read_csv(args.main / "judgment.csv")
    blocks += h1_section(frame) + block_a(frame, args.root.resolve()) + block_b(frame, pulses, pd.read_csv(args.main / "fits.csv"))
    blocks += block_c(frame, condition_frame, judgment) + block_d(frame) + block_e(frame) + anomaly_section(frame)
    (args.main / "blocks.md").write_text("\n".join(blocks), encoding="utf-8")
    variation, lines = variation_section(frame, prelim)
    variation.to_csv(args.main / "variation.csv", index=False, encoding="utf-8")
    (args.main / "variation.md").write_text("\n".join(lines), encoding="utf-8")
    (args.main / "sensitivity.md").write_text("\n".join(sensitivity_section(frame)), encoding="utf-8")
    compare = ["# 예비 대 본 측정", "", "예비 59회차를 S11 코드로 다시 계산한 값(`prelim_same_code/`)과 본 측정 값이다. 설정이 같은 조건끼리만 비교한다. 예비는 판정이 아니다.", ""]
    compare += criteria_section(judgment, pd.read_csv(args.prelim / "judgment.csv")) + rtt_compare(prelim_all, frame) + pair_section(frame, prelim)
    (args.main / "prelim_vs_main.md").write_text("\n".join(compare), encoding="utf-8")
    print(", ".join(str(args.main / name) for name in ("rtt.md", "blocks.md", "variation.md", "sensitivity.md", "prelim_vs_main.md")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
