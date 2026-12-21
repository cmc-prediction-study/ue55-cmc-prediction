"""S20 1~3부: 학회지 원고의 노란 칸 값(5.1 실측 왕복 사분위범위, 표준편차 정의, H4-3 Mann-Whitney U)을 main2 원자료에서 낸다.
.venv/Scripts/python tools/review/s20_values.py
- 회차 값 두 가지를 회차마다 맞춘다: (판정) 판정 코드 출력 results/main2/per_run.csv(c905145, S11 판정 코드),
  (독립) tools/review/s20_lib.py가 원자료에서 다시 낸 값. 어긋나면 표를 쓰지 않고 종료 1이다.
- 통계는 판정 회차 값으로 낸다(H4-3 지표는 판정 코드의 회차별 trip_excess_ms). 3부는 사후 분석이고 판정이 아니다.
- 지연은 모두 왕복이다. 설정 왕복은 서버·클라이언트에 편도 절반씩, 실측 왕복은 클라이언트 ExactPing의 시행 구간 중앙값이다.
- 11/6 측정(main)은 읽지 않는다. 원자료·판정 코드·등록 파일은 읽기만 한다.
쓰는 파일: results/main2/s20/values.md, run_check.csv, rtt_iqr.csv, sd_check.csv, h43_runs.csv, h43_mwu.csv
"""
import itertools
import math
import sys
import time
from fractions import Fraction
from pathlib import Path

import numpy as np
import pandas as pd
import scipy
import yaml
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
import s20_lib as lib  # noqa: E402

REPO = lib.REPO
JUDGED = REPO / "results" / "main2" / "per_run.csv"
OUT = REPO / "results" / "main2" / "s20"
TOLERANCE = 1e-6  # 회차 값 대조 허용 차(ms·초·회). 같은 원자료·같은 정의면 부동소수 반올림만 남는다
SET_RTTS = (0, 50, 100, 200, 400)
# 원고 5.1에 이미 적은 값(회차 수, 실측 왕복 중앙값 ms, 높은 무리 회차 수). 다르면 멈춘다.
MS_51 = {"runs": (15, 15, 105, 20, 15), "median": (15.0, 82.0, 137.0, 237.9, 437.7), "high": (2, 1, 17, 7, 2)}
# 2부: (원고 절, 조건, 지표, 배율, 설명, 원고 평균, 원고 표준편차, 소수 자리)
SD_ITEMS = [
    ("5.2", "A_mbase_a005", "gap_s_mean", 1e3, "평균 전송 간격(ms), 허용 기준 3.0 cm², 최소 보정 간격 0.05초", 65.1, 1.6, 1),
    ("5.2", "A_mbase_a01", "gap_s_mean", 1e3, "평균 전송 간격(ms), 허용 기준 3.0 cm², 최소 보정 간격 0.1초", 113.7, 0.8, 1),
    ("5.2", "A_mbase_a02", "gap_s_mean", 1e3, "평균 전송 간격(ms), 허용 기준 3.0 cm², 최소 보정 간격 0.2초", 205.3, 0.4, 1),
    ("5.4", "C_l2_rotate", "corr_sent_per_min", 1, "보낸 보정(분당), 회전 240°/s, 손실 2%", 53.6, 6.5, 1),
    ("5.4", "C_l5_rotate", "corr_sent_per_min", 1, "보낸 보정(분당), 회전 240°/s, 손실 5%", 136.2, 13.0, 1),
    ("5.4", "C_l2_irregular", "corr_sent_per_min", 1, "보낸 보정(분당), 불규칙, 손실 2%", 2.6, 0.9, 1),
    ("5.4", "C_l5_irregular", "corr_sent_per_min", 1, "보낸 보정(분당), 불규칙, 손실 5%", 10.6, 4.4, 1),
    ("5.5", "A_mbase_a01", "trip_excess_ms", 1, "송신→그 보정 수신 − 실측 왕복(ms), 설정 왕복 100 ms, 호스트 60 fps", 8.63, 2.74, 2),
    ("5.5", "D_h45_rtt100", "trip_excess_ms", 1, "같은 값, 설정 왕복 100 ms, 호스트 45 fps", 17.27, 2.59, 2),
    ("5.5", "D_h30_rtt100", "trip_excess_ms", 1, "같은 값, 설정 왕복 100 ms, 호스트 30 fps", 17.48, 0.14, 2),
    ("5.5", "D_h60_rtt200", "trip_excess_ms", 1, "같은 값, 설정 왕복 200 ms, 호스트 60 fps", 8.18, 0.92, 2),
    ("5.5", "D_h45_rtt200", "trip_excess_ms", 1, "같은 값, 설정 왕복 200 ms, 호스트 45 fps", 12.20, 1.58, 2),
    ("5.5", "D_h30_rtt200", "trip_excess_ms", 1, "같은 값, 설정 왕복 200 ms, 호스트 30 fps", 18.14, 0.96, 2),
    ("5.6", "E_baseline_rtt400", "reaction_ms", 1, "반응 지연(ms), 기준 폰, 설정 왕복 400 ms", 457.0, 14.9, 1),
    ("5.6", "E_character_rtt400", "reaction_ms", 1, "반응 지연(ms), CMC, 설정 왕복 400 ms", 17.6, 0.1, 1),
    ("5.6", "E_baseline_rtt400", "rtt_ms", 1, "실측 왕복(ms), 기준 폰 회차, 설정 왕복 400 ms", 441.4, 8.2, 1),
]
# 3부: 블록 D 조건(설정 왕복 ms, 호스트 fps) → 조건 이름. 60 fps·100 ms는 블록 A·D 공통 조건 A_mbase_a01이다.
D_CONDITIONS = {(100, 60): "A_mbase_a01", (100, 45): "D_h45_rtt100", (100, 30): "D_h30_rtt100",
                (200, 60): "D_h60_rtt200", (200, 45): "D_h45_rtt200", (200, 30): "D_h30_rtt200"}
COMPARISONS = [("a", (100, 60), (100, 45)), ("b", (100, 45), (100, 30)), ("c", (200, 60), (200, 45)), ("d", (200, 45), (200, 30))]
MS_RANGES = {(100, 45): (13.87, 21.00), (100, 30): (17.32, 17.67)}  # 원고 5.5의 회차 범위


def fmt(value, digits: int = 1) -> str:
    return "" if value is None or (isinstance(value, float) and math.isnan(value)) else f"{value:.{digits}f}"


def table(head: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *["| " + " | ".join(str(c) for c in row) + " |" for row in rows], ""]


def in_block(frame: pd.DataFrame, tag: str) -> pd.DataFrame:
    return frame[frame["block"].astype(str).str.split(",").map(lambda tags: tag in tags)]


# ---------------------------------------------------------------- 회차 값: 판정 출력과 독립 계산 대조
def independent_values(runs: list[dict], threshold_cm: float) -> pd.DataFrame:
    """190회차 모두 실측 왕복, 블록 A 전송 간격, 블록 C 보낸 보정/분, 블록 D 송신→수신 − 실측 왕복, 블록 E 반응 지연."""
    rows = []
    for run in runs:
        rid, tags = run["run_id"], run["blocks"]
        row = {"run_id": rid} | lib.rtt(rid)
        if "A" in tags:
            row |= lib.send_gap(rid)
        if "C" in tags:
            row["corr_sent_per_min"] = lib.corr_sent_per_min(rid, run["trial_seconds"])
        if "D" in tags:
            row |= lib.trip(rid, row["rtt_ms"])
        if "E" in tags:
            row |= lib.reaction(rid, threshold_cm)
        rows.append(row)
    return pd.DataFrame(rows)


def check_runs(runs: list[dict], judged: pd.DataFrame, mine: pd.DataFrame) -> tuple[pd.DataFrame, list[str], bool]:
    """회차 묶음(같은 190회차, 같은 조건 값)과 회차 값(지표마다 최대 차)을 맞춘다."""
    lines, ok = [], True
    ids_judged, ids_mine = set(judged["run_id"]), {run["run_id"] for run in runs}
    same_set = ids_judged == ids_mine
    ok &= same_set
    meta = pd.DataFrame(runs).set_index("run_id")
    j = judged.set_index("run_id")
    cond_diff = sum(int(meta.loc[rid, key] != j.loc[rid, col]) for rid in ids_judged & ids_mine
                    for key, col in (("condition_id", "condition_id"), ("set_rtt_ms", "set_rtt_ms"), ("set_host_fps", "set_host_fps"),
                                     ("set_loss_pct", "set_loss_pct"), ("predict", "predict")))
    ok &= cond_diff == 0
    lines += [f"- 회차 묶음: 판정 출력 {len(ids_judged)}회차, 독립 목록 {len(ids_mine)}회차, 같은 집합 {'예' if same_set else '아니오'}. "
              f"조건 값(조건 이름·설정 왕복·호스트 fps·손실·폰) 다른 칸 {cond_diff}."]
    merged = judged.merge(mine, on="run_id", suffixes=("_judged", "_mine"))
    records = []
    for metric, column in (("rtt_ms", "rtt_ms"), ("rtt_ms", "rtt_phase_ms"), ("gap_s_mean", "gap_s_mean"), ("gap_s_mean", "gap_world_s_mean"),
                           ("corr_sent_per_min", "corr_sent_per_min"), ("trip_pairs", "trip_pairs"), ("trip_mean_ms", "trip_mean_ms"),
                           ("trip_excess_ms", "trip_excess_ms"), ("reaction_onsets", "reaction_onsets"), ("reaction_missing", "reaction_missing"),
                           ("reaction_ms", "reaction_ms")):
        left = merged[f"{metric}_judged"] if f"{metric}_judged" in merged else merged[metric]
        right = merged[f"{column}_mine"] if f"{column}_mine" in merged else merged[column]
        pair = pd.DataFrame({"run_id": merged["run_id"], "judged": left, "mine": right}).dropna(subset=["mine"])
        diff = (pair["judged"] - pair["mine"]).abs()
        alternative = column in ("rtt_phase_ms", "gap_world_s_mean")  # 같은 값을 다른 열·다른 자르기로 잰 대조. 허용 차를 따로 본다
        limit = 1e-4 if column == "gap_world_s_mean" else TOLERANCE  # world_s는 %.6f 반올림 기록이라 1e-6 초 단위 차가 남는다
        passed = bool(len(pair)) and bool(pair["judged"].notna().all()) and float(diff.max()) <= limit
        if not alternative:
            ok &= passed
        records.append({"metric": metric, "independent": column, "runs": len(pair), "max_abs_diff": float(diff.max()) if len(pair) else math.nan,
                        "limit": limit, "pass": passed, "role": "대조(다른 경로)" if alternative else "판정 출력과 같은 정의"})
    check = pd.DataFrame(records)
    lines += table(["지표(판정 열)", "독립 계산 열", "회차", "최대 |차|", "허용", "같음", "뜻"],
                   [[r.metric, r.independent, r.runs, f"{r.max_abs_diff:.3g}", f"{r.limit:g}", "예" if r.pass_ else "아니오", r.role]
                    for r in check.rename(columns={"pass": "pass_"}).itertuples()])
    return check, lines, ok


# ---------------------------------------------------------------- 1부
def tukey_hinges(values: np.ndarray) -> tuple[float, float]:
    """Tukey 경첩: 홀수 n이면 중앙값을 양쪽 절반에 넣고, 각 절반의 중앙값."""
    v = np.sort(values)
    half = (len(v) + 1) // 2
    return float(np.median(v[:half])), float(np.median(v[len(v) - half:]))


def part1(judged: pd.DataFrame) -> tuple[pd.DataFrame, list[str], bool]:
    h60 = judged[judged["set_host_fps"] == 60].copy()
    h60["high_mine"] = (h60["rtt_ms"] - h60.groupby("set_rtt_ms")["rtt_ms"].transform("min")) > 8.0  # tables.rtt_high과 같은 규칙
    flag = h60["rtt_high"].map(lambda v: v is True or str(v).lower() == "true")
    rows, ok = [], True
    for index, rtt in enumerate(SET_RTTS):
        part = h60[h60["set_rtt_ms"] == rtt]
        v = part["rtt_ms"].to_numpy(dtype=float)
        lin = np.percentile(v, [25, 75])  # numpy 기본 method='linear'(Hyndman–Fan 7, Excel QUARTILE.INC)
        wei = np.percentile(v, [25, 75], method="weibull")  # Hyndman–Fan 6(Excel QUARTILE.EXC, SPSS·Minitab)
        tk = tukey_hinges(v)
        row = {"set_rtt_ms": rtt, "runs": len(v), "median_ms": float(np.median(v)), "q1_linear": lin[0], "q3_linear": lin[1],
               "q1_tukey": tk[0], "q3_tukey": tk[1], "q1_weibull": wei[0], "q3_weibull": wei[1], "min_ms": v.min(), "max_ms": v.max(),
               "high_runs": int(flag[part.index].sum()), "high_runs_recount": int(part["high_mine"].sum()),
               "cmc_runs": int((part["predict"] == "cmc").sum()), "baseline_runs": int((part["predict"] == "baseline").sum())}
        row["matches_manuscript"] = (row["runs"] == MS_51["runs"][index] and round(row["median_ms"], 1) == MS_51["median"][index]
                                     and row["high_runs"] == MS_51["high"][index] == row["high_runs_recount"])
        ok &= row["matches_manuscript"]
        rows.append(row)
    out = pd.DataFrame(rows)
    lines = [f"호스트 60 fps 회차 {len(h60)}개(CMC {int((h60['predict'] == 'cmc').sum())}, 기준 폰 {int((h60['predict'] == 'baseline').sum())}). "
             "회차 값 = 회차별 실측 왕복(클라이언트 ExactPing 시행 구간 중앙값, 왕복). 사분위는 회차 값의 분포다. "
             "높은 무리 = 같은 설정 왕복(호스트 60 fps) 안 최솟값보다 8 ms 넘게 큰 회차(per_run.csv `rtt_high`, 다시 센 값과 같다).", ""]
    lines += table(["설정 왕복(ms)", "회차(CMC+기준 폰)", "중앙값(ms)", "사분위범위 linear(ms)", "사분위범위 Tukey 경첩(ms)", "사분위범위 type 6(ms)",
                    "최솟값~최댓값(ms)", "높은 무리", "원고 값과 같음"],
                   [[f"{r.set_rtt_ms}", f"{r.runs} ({r.cmc_runs}+{r.baseline_runs})", fmt(r.median_ms), f"{fmt(r.q1_linear)}~{fmt(r.q3_linear)}",
                     f"{fmt(r.q1_tukey)}~{fmt(r.q3_tukey)}", f"{fmt(r.q1_weibull)}~{fmt(r.q3_weibull)}", f"{fmt(r.min_ms)}~{fmt(r.max_ms)}",
                     r.high_runs, "예" if r.matches_manuscript else "**아니오**"] for r in out.itertuples()])
    lines += ["- linear = `numpy.percentile` 기본(method='linear', Hyndman–Fan 정의 7, Excel QUARTILE.INC, R 기본). 위치 1 + (n−1)p의 선형 보간.",
              "- Tukey 경첩 = 정렬한 값을 중앙값에서 나눈 두 절반(n이 홀수면 중앙값을 양쪽에 넣음)의 중앙값. 상자 그림의 경첩이다.",
              "- type 6 = `numpy.percentile(method='weibull')`(Hyndman–Fan 정의 6, Excel QUARTILE.EXC, SPSS·Minitab 기본). 위치 (n+1)p.", ""]
    return out, lines, ok


# ---------------------------------------------------------------- 2부
def part2(judged: pd.DataFrame, mine: pd.DataFrame) -> tuple[pd.DataFrame, list[str], pd.DataFrame, list[str]]:
    rows = []
    both = judged.merge(mine, on="run_id", suffixes=("", "_mine"))
    for section, cid, metric, scale, label, ms_mean, ms_sd, digits in SD_ITEMS:
        part = both[both["condition_id"] == cid]
        v = part[metric].to_numpy(dtype=float) * scale
        w = part[f"{metric}_mine" if f"{metric}_mine" in part else metric].to_numpy(dtype=float) * scale
        sd1, sd0 = float(np.std(v, ddof=1)), float(np.std(v, ddof=0))
        mean_ok = round(float(v.mean()), digits) == round(ms_mean, digits)
        is1, is0 = round(sd1, digits) == round(ms_sd, digits), round(sd0, digits) == round(ms_sd, digits)
        verdict = ("ddof=1과 같음(구별 안 됨: ddof=0도 같음)" if is1 and is0 else "ddof=1과 같음" if is1 else "ddof=0과 같음 → ddof=1 값으로 고침" if is0
                   else "둘 다 다름")
        rows.append({"section": section, "condition_id": cid, "metric": metric, "label": label, "runs": len(v), "ms_mean": ms_mean, "ms_sd": ms_sd,
                     "mean": float(v.mean()), "sd_ddof1": sd1, "sd_ddof0": sd0, "mean_mine": float(w.mean()), "sd_ddof1_mine": float(np.std(w, ddof=1)),
                     "digits": digits, "mean_ok": mean_ok, "verdict": verdict})
    out = pd.DataFrame(rows)
    lines = table(["절", "조건", "값", "회차", "원고 평균(표준편차)", "다시 낸 평균", "ddof=1", "ddof=0", "판정"],
                  [[r.section, f"`{r.condition_id}`", r.label, r.runs, f"{r.ms_mean:.{r.digits}f}({r.ms_sd:.{r.digits}f})",
                    f"{r.mean:.{r.digits}f}" + ("" if r.mean_ok else " **다름**"), f"{r.sd_ddof1:.{r.digits}f} ({r.sd_ddof1:.4f})",
                    f"{r.sd_ddof0:.{r.digits}f} ({r.sd_ddof0:.4f})", r.verdict] for r in out.itertuples()])
    # 블록 E CMC 5조건의 반응 지연 표준편차
    cmc = []
    for rtt in SET_RTTS:
        cid = f"E_character_rtt{rtt}"
        v = both.loc[both["condition_id"] == cid, "reaction_ms"].to_numpy(dtype=float)
        sd1, sd0 = float(np.std(v, ddof=1)), float(np.std(v, ddof=0))
        cmc.append({"condition_id": cid, "runs": len(v), "mean": float(v.mean()), "sd_ddof1": sd1, "sd_ddof0": sd0, "min": v.min(), "max": v.max(),
                    "le_01_raw": sd1 <= 0.1, "le_01_rounded": round(sd1, 1) <= 0.1})
    cmc_frame = pd.DataFrame(cmc)
    cmc_lines = table(["조건", "회차", "평균(ms)", "ddof=1(ms)", "ddof=0(ms)", "최솟값~최댓값(ms)", "ddof=1 ≤ 0.1 ms(반올림 전)", "소수 첫째 자리로 ≤ 0.1 ms"],
                      [[f"`{r.condition_id}`", r.runs, f"{r.mean:.2f}", f"{r.sd_ddof1:.3f}", f"{r.sd_ddof0:.3f}", f"{r.min:.2f}~{r.max:.2f}",
                        "예" if r.le_01_raw else "아니오", "예" if r.le_01_rounded else "아니오"] for r in cmc_frame.itertuples()])
    return out, lines, cmc_frame, cmc_lines


# ---------------------------------------------------------------- 3부
def exact_null(m: int, n: int) -> dict[Fraction, Fraction]:
    """동점 없는 순위에서 U(첫 표본 기준)의 정확 분포. C(m+n, m)개 배정을 모두 센다(scipy와 독립)."""
    counts: dict[int, int] = {}
    for chosen in itertools.combinations(range(1, m + n + 1), m):
        u = sum(chosen) - m * (m + 1) // 2
        counts[u] = counts.get(u, 0) + 1
    total = math.comb(m + n, m)
    return {u: Fraction(c, total) for u, c in sorted(counts.items())}


def u_first(x: np.ndarray, y: np.ndarray) -> float:
    """U1 = 첫 표본 x가 y보다 큰 쌍의 수(같으면 0.5). scipy의 U1과 같은 정의."""
    return float(sum((xi > yj) + 0.5 * (xi == yj) for xi in x for yj in y))


def enumerate_p(x: np.ndarray, y: np.ndarray) -> float:
    """두 표본을 합친 값의 모든 나눔(C(m+n, m))에서 |U1 − mn/2|가 관측 이상인 비율. 동점이 있어도 쓸 수 있는 정확 순열 p."""
    pooled, m = np.concatenate([x, y]), len(x)
    observed = abs(u_first(x, y) - m * len(y) / 2)
    hits = total = 0
    for chosen in itertools.combinations(range(len(pooled)), m):
        mask = np.zeros(len(pooled), dtype=bool)
        mask[list(chosen)] = True
        total += 1
        hits += abs(u_first(pooled[mask], pooled[~mask]) - m * len(y) / 2) >= observed - 1e-12
    return hits / total


def hodges_lehmann(first: np.ndarray, second: np.ndarray, null: dict, alpha: float = 0.05) -> dict:
    """Δ = 둘째 − 첫째. HL 추정 = 모든 쌍 차의 중앙값. 정확 신뢰구간 = [D(k), D(mn+1−k)], k − 1 = P(U ≤ c) ≤ α/2인 가장 큰 c."""
    diffs = np.sort([b - a for a in first for b in second])
    cdf, c = Fraction(0), -1
    for u, p in null.items():
        if cdf + p > Fraction(alpha / 2).limit_denominator(10 ** 6):
            break
        cdf += p
        c = u
    k = c + 1  # D(k)는 1부터 센다
    coverage = 1 - 2 * cdf
    return {"hl": float(np.median(diffs)), "ci_low": float(diffs[k - 1]), "ci_high": float(diffs[len(diffs) - k]), "k": k,
            "coverage": float(coverage), "coverage_frac": f"{coverage.numerator}/{coverage.denominator}", "diffs": diffs}


def part3(judged: pd.DataFrame, mine: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, list[str], dict]:
    d = in_block(judged, "D").merge(mine[["run_id", "trip_excess_ms"]], on="run_id", suffixes=("", "_mine"))
    values, run_rows = {}, []
    for key, cid in D_CONDITIONS.items():
        part = d[(d["set_rtt_ms"] == key[0]) & (d["set_host_fps"] == key[1])].sort_values("rep")
        assert set(part["condition_id"]) == {cid} and len(part) == 5, (key, set(part["condition_id"]), len(part))
        values[key] = part["trip_excess_ms"].to_numpy(dtype=float)
        run_rows.append({"set_rtt_ms": key[0], "set_host_fps": key[1], "condition_id": cid, **{f"r{int(r.rep)}": r.trip_excess_ms for r in part.itertuples()},
                         "mean": part["trip_excess_ms"].mean(), "sd_ddof1": part["trip_excess_ms"].std(ddof=1), "min": part["trip_excess_ms"].min(),
                         "max": part["trip_excess_ms"].max(), "max_abs_diff_mine": (part["trip_excess_ms"] - part["trip_excess_ms_mine"]).abs().max(),
                         "trip_pairs": int(part["trip_pairs"].sum())})
    runs = pd.DataFrame(run_rows)
    null = exact_null(5, 5)
    test_rows, extra = [], {}
    for name, first, second in COMPARISONS:
        x, y = values[first], values[second]
        res = stats.mannwhitneyu(x, y, alternative="two-sided", method="exact")
        u1 = float(res.statistic)
        u = min(u1, 25 - u1)
        ties = len(np.unique(np.concatenate([x, y]))) < 10
        p_null = min(1.0, float(2 * sum(p for uu, p in null.items() if uu <= u)))  # 동점 없을 때의 정확 분포, 양측 = 2 × P(U ≤ min)
        p_perm = enumerate_p(x, y)
        overlap = not (x.max() < y.min() or y.max() < x.min())
        test_rows.append({"comparison": name, "first": D_CONDITIONS[first], "second": D_CONDITIONS[second], "label": f"{first[0]} ms: {first[1]} 대 {second[1]} fps",
                          "n1": len(x), "n2": len(y), "U1": u1, "U": u, "p_exact": float(res.pvalue), "p_null_enum": p_null, "p_perm_enum": p_perm,
                          "p_bonferroni": min(1.0, 4 * float(res.pvalue)), "ties": ties, "ranges_overlap": overlap,
                          "first_range": f"{x.min():.2f}~{x.max():.2f}", "second_range": f"{y.min():.2f}~{y.max():.2f}",
                          "mean_diff_second_minus_first": float(y.mean() - x.mean()),
                          "second_inside_first": bool(x.min() <= y.min() and y.max() <= x.max())})
        if name == "b":
            extra = hodges_lehmann(x, y, null) | {"first": D_CONDITIONS[first], "second": D_CONDITIONS[second]}
    tests = pd.DataFrame(test_rows)
    lines = ["### 3-1. 블록 D 조건별 회차 값(이동 송신부터 그 보정 수신까지 − 실측 왕복, 회차 평균, ms)", "",
             "판정 코드의 회차별 `trip_excess_ms`(per_run.csv)다. 독립 계산과의 최대 차는 오른쪽 열. 회차 순서는 rep 1~5.", ""]
    lines += table(["설정 왕복(ms)", "호스트 fps", "조건", "r1", "r2", "r3", "r4", "r5", "평균", "표준편차(n−1)", "최솟값~최댓값", "보낸 보정(5회 합)", "독립 계산 최대 |차|"],
                   [[r.set_rtt_ms, r.set_host_fps, f"`{r.condition_id}`", *(f"{getattr(r, f'r{i}'):.2f}" for i in range(1, 6)), f"{r.mean:.2f}",
                     f"{r.sd_ddof1:.2f}", f"{r.min:.2f}~{r.max:.2f}", r.trip_pairs, f"{r.max_abs_diff_mine:.1e}"] for r in runs.itertuples()])
    rng = []
    for key, (lo, hi) in MS_RANGES.items():
        v = values[key]
        rng.append(f"{key[0]} ms {key[1]} fps {v.min():.2f}~{v.max():.2f}(원고 {lo:.2f}~{hi:.2f}, {'같음' if (round(v.min(), 2), round(v.max(), 2)) == (lo, hi) else '**다름**'})")
    lines += ["원고 범위 대조: " + "; ".join(rng) + ".", ""]
    lines += ["### 3-2. Mann-Whitney U 정확 검정(양측, 회차 5 대 5, 사후 분석, 판정 아님)", "",
              f"`scipy.stats.mannwhitneyu(x, y, alternative='two-sided', method='exact')`, SciPy {scipy.__version__}. x = 첫 조건, y = 둘째 조건. "
              "U1 = x 기준 통계량(x가 y보다 큰 쌍의 수), U = min(U1, 25 − U1)(원고에 적을 값). "
              "Bonferroni = p × 4(최대 1). 대조: 동점 없는 정확 분포를 252개 배정으로 센 p, 실제 값 10개의 252개 나눔으로 센 순열 p.", ""]
    lines += table(["비교", "첫 조건(x)", "둘째 조건(y)", "x 범위(ms)", "y 범위(ms)", "범위 겹침", "U1", "U", "정확 p", "Bonferroni(×4)", "대조 p(분포/순열)", "동점"],
                   [[f"{r.comparison}: {r.label}", f"`{r.first}`", f"`{r.second}`", r.first_range, r.second_range, "예" if r.ranges_overlap else "아니오",
                     f"{r.U1:g}", f"{r.U:g}", f"{r.p_exact:.4f}", f"{r.p_bonferroni:.4f}", f"{r.p_null_enum:.4f} / {r.p_perm_enum:.4f}",
                     "있음" if r.ties else "없음"] for r in tests.itertuples()])
    return runs, tests, lines, extra


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    started = time.time()
    params = yaml.safe_load((REPO / "analysis" / "params.yaml").read_text(encoding="utf-8"))
    judged = pd.read_csv(JUDGED)
    runs = lib.list_runs("main2")
    mine = independent_values(runs, float(params["motion_threshold_cm"]))
    check, check_lines, same = check_runs(runs, judged, mine)
    print("\n".join(check_lines))
    if not same:
        print("판정 출력과 독립 계산이 다르다. 표를 쓰지 않는다.")
        return 1
    rtt, p1_lines, p1_ok = part1(judged)
    print("\n".join(p1_lines))
    if not p1_ok:
        print("1부: 원고의 회차 수·중앙값·높은 무리 수와 다르다. 멈춘다(어느 묶음·정의에서 원고 값이 나오는지 먼저 찾는다).")
        return 1
    sd, p2_lines, cmc, cmc_lines = part2(judged, mine)
    print("\n".join(p2_lines + cmc_lines))
    d_runs, tests, p3_lines, hl = part3(judged, mine)
    print("\n".join(p3_lines))
    # 3-4. 원고가 미리 적은 것
    acd = tests[tests["comparison"].isin(["a", "c", "d"])]
    b = tests[tests["comparison"] == "b"].iloc[0]
    claim_acd = bool((~acd["ranges_overlap"]).all() and np.allclose(acd["p_exact"], 2 / 252) and np.allclose(acd["p_bonferroni"], 8 / 252))
    claim_b = bool(b["second_inside_first"] and b["p_exact"] >= 0.15)
    p34 = ["### 3-4. 원고가 미리 적은 것", "",
           f"- a·c·d: 회차 값이 겹치지 않음, U = 0, p = 2/252 = {2 / 252:.4f}(≈ 0.008), Bonferroni 8/252 = {8 / 252:.4f}(≈ 0.032) → "
           f"{'맞음' if claim_acd else '**다름**'}(p: " + ", ".join(f"{r.comparison} {r.p_exact:.5f}" for r in acd.itertuples()) + ").",
           f"- b: 45 fps 범위({b['first_range']})가 30 fps 범위({b['second_range']})를 감쌈 {'예' if b['second_inside_first'] else '아니오'}, "
           f"U = {b['U']:g}, p = {b['p_exact']:.4f} {'≥' if b['p_exact'] >= 0.15 else '<'} 0.15 → {'맞음' if claim_b else '**다름**'}.", ""]
    p35 = ["### 3-5. b의 Hodges-Lehmann 차이 추정과 정확 신뢰구간(심사 답변용, 원고에 아직 넣지 않음)", "",
           f"Δ = 30 fps − 45 fps(설정 왕복 100 ms, 판정 H4-3b와 같은 방향). 25개 쌍 차(30 fps 회차 값 − 45 fps 회차 값)의 중앙값이 HL 추정이다. "
           f"정확 신뢰구간은 U의 정확 분포(5 대 5)로 [D({hl['k']}), D({26 - hl['k']})]이고, 정확한 신뢰 수준은 {hl['coverage_frac']} = {hl['coverage']:.4f}다"
           "(95% 이상인 가장 좁은 구간; 5 대 5에서는 정확히 95%가 나오지 않는다).", "",
           f"- HL 추정 Δ = {hl['hl']:+.2f} ms, 정확 {hl['coverage'] * 100:.1f}% 신뢰구간 {hl['ci_low']:+.2f} ~ {hl['ci_high']:+.2f} ms. "
           f"(참고: 조건 평균의 차 = {b['mean_diff_second_minus_first']:+.4f} ms = 판정표 H4-3b 값)",
           "- 쌍 차 25개(정렬, ms): " + ", ".join(f"{v:+.2f}" for v in hl["diffs"]), ""]
    print("\n".join(p34 + p35))
    OUT.mkdir(parents=True, exist_ok=True)
    check.to_csv(OUT / "run_check.csv", index=False, encoding="utf-8")
    mine.to_csv(OUT / "independent_per_run.csv", index=False, encoding="utf-8")
    rtt.to_csv(OUT / "rtt_iqr.csv", index=False, encoding="utf-8")
    sd.to_csv(OUT / "sd_check.csv", index=False, encoding="utf-8")
    cmc.to_csv(OUT / "sd_check_e_cmc.csv", index=False, encoding="utf-8")
    d_runs.to_csv(OUT / "h43_runs.csv", index=False, encoding="utf-8")
    tests.to_csv(OUT / "h43_mwu.csv", index=False, encoding="utf-8")
    pd.DataFrame({"diff_30_minus_45_ms": hl["diffs"]}).to_csv(OUT / "h43_b_pair_diffs.csv", index=False, encoding="utf-8")
    text = ["# S20 학회지 보완 값(main2 190회차, 원자료에서 다시 냄)", "",
            "만든 명령: `.venv/Scripts/python tools/review/s20_values.py`. 회차 값은 판정 코드 출력(`results/main2/per_run.csv`)이고, "
            "`tools/review/s20_lib.py`(판정 코드를 import하지 않음)가 원자료에서 다시 낸 값과 회차마다 맞췄다. 지연은 모두 왕복이다. "
            "11/6 측정(main)은 쓰지 않았다. 3부는 사후 분석이며 판정(prereg-v2)이 아니다.", "",
            "## 0. 판정 출력과 독립 계산 대조", ""] + check_lines + [
            "`rtt_phase_ms`(net 표 자신의 trial_phase로 자름)와 `gap_world_s_mean`(world_s 차)은 같은 값을 다른 경로로 잰 대조다.", "",
            "## 1부. 5.1 실측 왕복의 사분위범위", ""] + p1_lines + [
            "## 2부. 표준편차 정의", "", "원고 값은 results/main2/blocks.md에서 옮긴 값이다(blocks.md는 `tools/s11_tables.py` spread, `std(ddof=1)`). "
            "괄호 안 넷째 자리 값은 반올림 전.", ""] + p2_lines + [
            "### 블록 E CMC 5조건의 반응 지연 표준편차", ""] + cmc_lines + [
            "## 3부. H4-3 네 비교의 Mann-Whitney U 정확 검정(사후 분석, 판정 아님)", ""] + p3_lines + p34 + p35
    (OUT / "values.md").write_text("\n".join(text), encoding="utf-8")
    print(f"→ {OUT} ({time.time() - started:.0f}초)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
