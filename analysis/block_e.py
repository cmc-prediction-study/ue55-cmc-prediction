"""블록 E: 반응 지연. 입력 시작 → 화면 위치가 처음 움직인 시각. 위치는 두 폰 공통 cli_pose다(S5)."""
import math

import numpy as np
import pandas as pd

BASELINE_TABLE = "client_cli_pose"  # 그 프레임에 그리는 위치. 두 폰 공통, S5부터 있다


def onsets(moves: pd.DataFrame) -> pd.DataFrame:
    """가속이 0에서 0이 아닌 값으로 바뀐 행. Z는 빼고 본다."""
    moving = np.hypot(moves["accel_x"], moves["accel_y"]) > 0
    return moves[moving & ~moving.shift(1, fill_value=False)]


def input_onsets(cli_input: pd.DataFrame) -> pd.DataFrame:
    """S4 재생 입력이 0에서 0이 아닌 값으로 바뀐 프레임. cli_send의 가속보다 앞선 진짜 입력 시각이다."""
    active = (cli_input["move_fwd"].abs() + cli_input["move_right"].abs()) > 0
    return cli_input[active & ~active.shift(1, fill_value=False)]


def reaction_latency(positions: pd.DataFrame, onset_qpc, threshold_cm: float) -> list[float]:
    """positions: qpc_s, x, y가 시각 순. 각 시작 직전 위치에서 XY로 threshold_cm를 넘은 첫 행까지의 초.
    시작 지점의 Z 변화를 재지 않으려고 XY만 본다(S3 보고 5절). 다음 시작 전에 안 움직이면 NaN이다."""
    qpc = positions["qpc_s"].to_numpy()
    xy = positions[["x", "y"]].to_numpy()
    starts = list(onset_qpc)
    out = []
    for index, start in enumerate(starts):
        first = int(np.searchsorted(qpc, start))
        base = xy[max(first - 1, 0)]
        limit = int(np.searchsorted(qpc, starts[index + 1])) if index + 1 < len(starts) else len(qpc)
        moved = np.flatnonzero(np.linalg.norm(xy[first:limit] - base, axis=1) > threshold_cm)
        out.append(float(qpc[first + moved[0]] - start) if len(moved) else math.nan)
    return out


def cmc_positions(send: pd.DataFrame) -> pd.DataFrame:
    new = send[send["move_type"] == "New"]
    return pd.DataFrame({"qpc_s": new["qpc_s"], "x": new["saved_end_loc_x"], "y": new["saved_end_loc_y"]})


def positions(run) -> pd.DataFrame | None:
    """cli_pose, 없으면(S3, S4 회차) cli_send의 저장 위치. 둘 다 없으면(계측 끔) None이다."""
    pose = run.table(BASELINE_TABLE)
    if pose is not None:
        return pd.DataFrame({"qpc_s": pose["qpc_s"], "x": pose["loc_x"], "y": pose["loc_y"]})
    send = run.table("client_cli_send")
    return None if send is None else cmc_positions(send)


def metrics(run, params: dict) -> dict:
    """입력 시작은 S4 cli_input, 없으면(S3 회차) cli_send의 첫 비0 가속이다.
    reaction_ms는 화면에서 보이는 기준(motion_threshold_cm), reaction_low_ms는 첫 이동 기준(motion_threshold_low_cm)이다.
    회차 값은 입력 시작들의 중앙값이다(docs/criteria.yaml metrics.reaction_ms). 평균은 예비 측정(수정본 1차 그림 7)과
    같은 통계로 대조하려고 reaction_mean_ms, reaction_low_mean_ms로 남긴다(S11-fix)."""
    where = positions(run)
    if where is None:
        return {}
    played = run.table("client_cli_input")
    start = input_onsets(played) if played is not None else onsets(run.table("client_cli_send").query("move_type == 'New'"))
    start = start[start["frame"].isin(run.trial_frames("client"))]
    if start.empty:
        return {"reaction_onsets": 0}
    values = np.array(reaction_latency(where, start["qpc_s"], params["motion_threshold_cm"]))
    low = np.array(reaction_latency(where, start["qpc_s"], params["motion_threshold_low_cm"]))
    out = {"reaction_onsets": len(start), "reaction_missing": int(np.isnan(values).sum())}
    if np.isnan(values).all():
        return out
    middle = float(np.nanmedian(values))
    out |= {"reaction_ms": middle * 1e3, "reaction_frames": middle * float(run.args["client_fps"]),
            "reaction_mean_ms": float(np.nanmean(values)) * 1e3}
    if not np.isnan(low).all():
        out |= {"reaction_low_ms": float(np.nanmedian(low)) * 1e3, "reaction_low_mean_ms": float(np.nanmean(low)) * 1e3}
    return out
