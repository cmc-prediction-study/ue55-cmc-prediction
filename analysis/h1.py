"""H1(블록 A): 보정 결정과 전송. 분류와 규칙 대조는 run_stats, s3_crosscheck의 값을 쓴다."""
import math

import numpy as np
import pandas as pd

from .reuse import cells, s3_crosscheck

CORRECTION = "correction_decided"
SKIP = "skipped_delay_bounds"
# H1 ④를 보정 종류별로 나눈 열 이름. 판정은 세 종류의 합계다(S11 해석 2).
KIND_NAMES = {"correction_decided": "decided", "forced": "forced", "force_client_update": "force_update"}


def after_correction_by_kind(judge: pd.DataFrame) -> dict:
    """H1 ④의 분모(보정 뒤 같은 프레임 판정)를 그 프레임에서 처음 결정된 보정의 종류별로 나눈다. 합은 s3_crosscheck.bypass_row와 같다.
    세 종류 모두 같은 보정 가지에 들어가 LastUpdateTime을 갱신한다(CMC.cpp:10143-10144, 10196). 행 순서가 처리 순서다."""
    out = {f"{verb}_after_{name}": 0 for name in KIND_NAMES.values() for verb in ("skipped", "judged")}
    for _, group in judge.groupby("frame", sort=False):
        results = group["result"].tolist()
        first = next((index for index, kind in enumerate(results) if kind in KIND_NAMES), None)
        if first is None:
            continue
        for kind in results[first + 1:]:
            out[f"{'skipped' if kind == SKIP else 'judged'}_after_{KIND_NAMES[results[first]]}"] += 1
    return out


def inject_to_correction(inject: pd.DataFrame, judge: pd.DataFrame) -> list[float]:
    """서버 상태가 바뀐 행마다 첫 보정 결정까지의 초(qpc). 03 6절 '상태 변화부터 보정까지의 시간'이다.
    프레임 M에 바꾼 값은 M+1에 받은 이동부터 적용되고(S4 계획 3.3절), 다음 변경 전에 결정이 없으면 NaN이다."""
    decided = judge[judge["result"] == CORRECTION]
    frames = inject["frame"].tolist()
    out = []
    for index, (frame, qpc) in enumerate(zip(frames, inject["qpc_s"])):
        limit = frames[index + 1] if index + 1 < len(frames) else math.inf
        found = decided[(decided["frame"] > frame) & (decided["frame"] <= limit)]
        out.append(float(found["qpc_s"].iloc[0] - qpc) if len(found) else math.nan)
    return out


def _inject_metrics(run) -> dict:
    inject = run.table("host_srv_inject")
    if inject is None or inject.empty:
        return {}
    values = inject_to_correction(inject, run.table("host_srv_judge"))
    return {"inject_changes": len(values), "inject_no_correction": int(np.isnan(values).sum()),
            "inject_to_correction_ms": float(np.nanmean(values)) * 1e3 if not np.isnan(values).all() else math.nan}


def metrics(run) -> dict:
    summary = run.summary()
    if summary is None:
        return {}
    judge, send = summary["judge"], summary["send"]
    threshold = cells(s3_crosscheck.threshold_row(run.id))
    bypass = cells(s3_crosscheck.bypass_row(run.id))
    minutes = float(run.args["trial_seconds"]) / 60
    rows = run.trial("host_srv_send")
    large = int((rows["result"].isin(("corr_sent", "corr_dropped")) & (rows["large_correction"] == 1)).sum())
    decided = judge["result"].get("correction_decided", 0)
    sent = send["result"].get("corr_sent", 0)
    return {"corr_decided": decided, "corr_forced": judge["result"].get("forced", 0),
            "corr_force_update": judge["result"].get("force_client_update", 0), "corr_sent": sent, "corr_large": large,
            "corr_dropped": send["result"].get("corr_dropped", 0), "ack_sent": send["result"].get("ack_sent", 0),
            "ack_dropped": send["result"].get("ack_dropped", 0), "send_none": send["result"].get("none", 0),
            "judge_good": judge["result"].get("good", 0), "judge_rows": sum(judge["result"].values()),
            "corr_decided_per_min": decided / minutes, "corr_sent_per_min": sent / minutes,
            "below_mpes_corrections": judge["disagree_below_mpes"], "good_above_mpes": judge["disagree_good_above_mpes"],
            "gap_le_threshold": int(threshold[4]), "drop_gt_threshold": int(threshold[5]),
            "skipped_same_frame": judge["result"].get("skipped_delay_bounds", 0),
            "skipped_after_correction": int(bypass[6]), "judged_after_correction": int(bypass[7]),
            "frames_without_call": send["frames_without_call"]} | after_correction_by_kind(run.trial("host_srv_judge")) | _inject_metrics(run)
