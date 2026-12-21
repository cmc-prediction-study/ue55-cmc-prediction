"""H3(블록 C): RPC 손실, 보정 사건과 직전 손실의 연결, 입력이 바뀌기 직전인지."""
import json
import math

import numpy as np
import pandas as pd
from scipy import stats

from .reuse import s3_crosscheck

CORRECTIONS = ("correction_decided", "forced", "force_client_update")
SKIPPED = "skipped_delay_bounds"
CELLS = ("linked_changed", "linked_other", "unlinked_changed", "unlinked_other")


def rpc_table(send: pd.DataFrame, move: pd.DataFrame, low: float, high: float) -> pd.DataFrame:
    """구간 안의 RPC마다 한 행. New가 서버에 New로 안 왔으면 손실이다(s3_crosscheck.loss_report와 같은 정의)."""
    rpcs = send[(send["move_type"] == "New") & (send["ts"].astype(float).between(low, high))].reset_index(drop=True)
    arrived_new = set(move.loc[move["move_type"] == "New", "client_ts"])
    recovered = set(move.loc[(move["move_type"] == "Old") & (move["result"] == "processed"), "client_ts"])
    return rpcs.assign(lost=~rpcs["ts"].isin(arrived_new), recovered=rpcs["ts"].isin(recovered))


def angle_deg(a, b) -> float:
    """가속 방향 차이. 둘 다 0이면 0, 한쪽만 0이면 180이다(0↔비0 전환은 결합 금지, CMC.cpp:12676-12858)."""
    norm_a, norm_b = np.linalg.norm(a), np.linalg.norm(b)
    if norm_a == 0 and norm_b == 0:
        return 0.0
    if norm_a == 0 or norm_b == 0:
        return 180.0
    return math.degrees(math.acos(float(np.clip(np.dot(a, b) / (norm_a * norm_b), -1, 1))))


def loss_events(rpcs: pd.DataFrame, change_angle_deg: float) -> pd.DataFrame:
    """이어진 손실을 한 사건으로 묶는다. 서버는 다음에 도착한 이동의 입력으로 묶음 전체의 시간을 덮는다."""
    accel = rpcs[["accel_x", "accel_y", "accel_z"]].to_numpy()
    important = rpcs["important"].to_numpy()
    lost = rpcs["lost"].to_numpy()
    out = []
    index = 0
    while index < len(rpcs):
        if not lost[index]:
            index += 1
            continue
        end = index
        while end + 1 < len(rpcs) and lost[end + 1]:
            end += 1
        following = end + 1
        has_next = following < len(rpcs)
        angles = [angle_deg(accel[i], accel[following]) for i in range(index, end + 1)] if has_next else [0.0]
        out.append({"start": index, "end": end, "length": end - index + 1, "next": following if has_next else -1,
                    "angle_deg": max(angles), "changed_direct": has_next and max(angles) > change_angle_deg,
                    "changed_ack": bool(has_next and important[index] == 0 and important[following] == 1),
                    "recovered": int(rpcs["recovered"].iloc[index:end + 1].sum())})
        index = following
    return pd.DataFrame(out, columns=["start", "end", "length", "next", "angle_deg", "changed_direct",
                                      "changed_ack", "recovered"])


def base_rates(rpcs: pd.DataFrame, change_angle_deg: float) -> dict:
    """모든 RPC 가운데 '다음 이동에서 입력이 바뀜'의 비율. 손실이 입력과 무관할 때의 기대 비율이다."""
    accel = rpcs[["accel_x", "accel_y", "accel_z"]].to_numpy()
    important = rpcs["important"].to_numpy()
    pairs = len(rpcs) - 1
    if pairs < 1:
        return {"direct": math.nan, "ack": math.nan}
    direct = sum(angle_deg(accel[i], accel[i + 1]) > change_angle_deg for i in range(pairs))
    ack = sum(important[i] == 0 and important[i + 1] == 1 for i in range(pairs))
    return {"direct": direct / pairs, "ack": ack / pairs}


def episode_heads(judge: pd.DataFrame) -> pd.DataFrame:
    """보정 사건의 첫 판정. 앞선 판정(건너뜀 제외)이 정상인 보정 결정이다.
    오차는 보정이 도착할 때까지 이어지므로 뒤따르는 결정은 같은 원인을 다시 세는 것이다."""
    previous_correction = False
    heads = []
    for index, result in enumerate(judge["result"]):
        if result == SKIPPED:
            continue
        correction = result in CORRECTIONS
        if correction and not previous_correction:
            heads.append(index)
        previous_correction = correction
    return judge.iloc[heads].reset_index(drop=True)


def link_heads(heads: pd.DataFrame, rpcs: pd.DataFrame, events: pd.DataFrame, window: int) -> pd.DataFrame:
    """첫 판정마다 직전 손실까지의 RPC 거리와, 창 안이면 그 손실 사건을 찾는다."""
    position = {stamp: index for index, stamp in enumerate(rpcs["ts"])}
    ends = events["end"].to_numpy()
    out = []
    for stamp in heads["client_ts"]:
        index = position.get(stamp)
        earlier = np.flatnonzero(ends < index) if index is not None else []
        if len(earlier) == 0:
            out.append({"client_ts": stamp, "distance": -1, "event": -1})
            continue
        event = int(earlier[-1])
        distance = index - int(ends[event])
        out.append({"client_ts": stamp, "distance": distance, "event": event if distance <= window else -1})
    return pd.DataFrame(out, columns=["client_ts", "distance", "event"])


def concentration(events: pd.DataFrame, linked: set[int], column: str) -> dict:
    """연결된 손실과 그 밖의 손실로 나눈 2×2 표."""
    changed = events[column].to_numpy(bool)
    is_linked = np.isin(np.arange(len(events)), list(linked))
    return {"linked_changed": int((is_linked & changed).sum()), "linked_other": int((is_linked & ~changed).sum()),
            "unlinked_changed": int((~is_linked & changed).sum()), "unlinked_other": int((~is_linked & ~changed).sum())}


def fisher_p(counts: dict) -> float:
    """연결 표시를 섞는 순열 검정의 정확한 값이다(한쪽)."""
    table = [[counts["linked_changed"], counts["linked_other"]], [counts["unlinked_changed"], counts["unlinked_other"]]]
    if sum(table[0]) == 0:
        return math.nan
    return float(stats.fisher_exact(table, alternative="greater")[1])


def velocity_steps(pose: pd.DataFrame) -> pd.Series:
    """프레임마다 다음 프레임까지 클라이언트 속도 벡터(XY)가 바뀐 크기(cm/s). 마지막 프레임은 NaN이다."""
    step = np.linalg.norm(pose[["vel_x", "vel_y"]].diff().shift(-1).to_numpy(), axis=1)
    return pd.Series(step, index=pose["frame"].to_numpy())


def velocity_changing(rpcs: pd.DataFrame, events: pd.DataFrame, steps: pd.Series, threshold: float) -> np.ndarray:
    """손실 사건의 첫 이동을 보낸 프레임에서 속도가 threshold(cm/s)보다 바뀌었는지."""
    if events.empty:
        return np.array([], bool)
    return steps.reindex(rpcs["frame"].to_numpy()[events["start"].to_numpy()]).to_numpy() > threshold


def speed_metrics(run, rpcs: pd.DataFrame, events: pd.DataFrame, wide: pd.DataFrame, threshold: float) -> dict:
    """H3의 연결 창과 속도 변화. 연결된 손실은 사건 단위다(보정 사건 여럿이 한 손실을 가리키면 한 번 센다)."""
    pose = run.table("client_cli_pose")
    if pose is None:
        return {}
    steps = velocity_steps(pose)
    reached = sorted(set(wide.loc[wide["event"] >= 0, "event"]))
    changing = velocity_changing(rpcs, events, steps, threshold)
    frames = steps[steps.index.isin(run.trial_frames("client"))].dropna()
    return {"loss_linked_wide": len(reached), "loss_linked_wide_changing": int(changing[reached].sum()), "loss_events_changing": int(changing.sum()),
            "speed_frames": len(frames), "speed_frames_changing": int((frames > threshold).sum())}


def metrics(run, params: dict) -> dict:
    send, move, judge = run.table("client_cli_send"), run.table("host_srv_move"), run.table("host_srv_judge")
    if send is None:
        return {}
    if not send[(send["move_type"] == "New") & send["frame"].isin(run.trial_frames("client"))].shape[0]:
        return {}  # 시행 안에 이동이 없는 회차. s3_crosscheck.window가 구간을 못 만든다.
    low, high = s3_crosscheck.window(run.dir)
    rpcs = rpc_table(send, move, low, high)
    events = loss_events(rpcs, params["change_angle_deg"])
    heads = episode_heads(judge[judge["client_ts"].astype(float).between(low, high)])
    links = link_heads(heads, rpcs, events, params["link_window_rpcs"])
    wide = link_heads(heads, rpcs, events, params["link_window_wide_rpcs"])
    near = set(links.loc[links["event"] >= 0, "event"])
    rates = base_rates(rpcs, params["change_angle_deg"])
    histogram = {int(k): int(v) for k, v in links["distance"].value_counts().sort_index().items()}
    out = {"rpcs": len(rpcs), "rpc_lost": int(rpcs["lost"].sum()), "rpc_loss_pct": float(rpcs["lost"].mean() * 100),
           "loss_events": len(events), "loss_events_multi": int((events["length"] >= 2).sum()),
           "loss_longest": int(events["length"].max()) if len(events) else 0,
           "loss_recovered": int(events["recovered"].sum()), "episodes": len(heads),
           "episodes_linked": int((links["event"] >= 0).sum()), "episodes_linked_wide": int((wide["event"] >= 0).sum()),
           "episode_distance_hist": json.dumps(histogram), "base_rate_direct": rates["direct"], "base_rate_ack": rates["ack"]}
    for column, name in (("changed_direct", "direct"), ("changed_ack", "ack")):
        out |= {f"{name}_{key}": value for key, value in concentration(events, near, column).items()}
    return out | speed_metrics(run, rpcs, events, wide, params["speed_change_cm_s"])


def speed_pooled(frame: pd.DataFrame) -> dict:
    """회차를 합친 손실 대비 연결 비율과, 연결된 손실 대 전체 프레임의 속도 변화. Fisher 표의 둘째 행은 연결된 손실을 뺀 프레임이다."""
    linked, events = int(frame["loss_linked_wide"].sum()), int(frame["loss_events"].sum())
    changing, frames = int(frame["loss_linked_wide_changing"].sum()), int(frame["speed_frames"].sum())
    frames_changing = int(frame["speed_frames_changing"].sum())
    share = changing / linked if linked else math.nan
    base = frames_changing / frames if frames else math.nan
    table = [[changing, linked - changing], [frames_changing - changing, frames - frames_changing - (linked - changing)]]
    return {"h3_link_ratio": linked / events if events else math.nan, "h3_speed_linked": linked, "h3_speed_share": share, "h3_speed_frames_share": base,
            "h3_speed_excess": share - base, "h3_speed_fisher_p": float(stats.fisher_exact(table, alternative="greater")[1]) if linked else math.nan}


def pooled(frame: pd.DataFrame) -> dict:
    """조건 안의 회차를 합쳐 계산한다. 회차 하나는 표본이 작다."""
    out = speed_pooled(frame) if "loss_linked_wide" in frame else {}
    for name in ("direct", "ack"):
        counts = {key: int(frame[f"{name}_{key}"].sum()) for key in CELLS}
        linked = counts["linked_changed"] + counts["linked_other"]
        changed = counts["linked_changed"] + counts["unlinked_changed"]
        other = counts["linked_other"] + counts["unlinked_other"]
        share = counts["linked_changed"] / linked if linked else math.nan
        base = float(frame[f"base_rate_{name}"].mean())
        out |= {f"h3_{name}_linked": linked, f"h3_{name}_share": share, f"h3_{name}_base_rate": base,
                f"h3_{name}_lift": share / base if base else math.nan, f"h3_{name}_fisher_p": fisher_p(counts),
                f"h3_{name}_follow_changed": counts["linked_changed"] / changed if changed else math.nan,
                f"h3_{name}_follow_other": counts["linked_other"] / other if other else math.nan}
    return out
