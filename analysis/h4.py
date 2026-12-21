"""H4(블록 D): 보정 전송 간격의 프레임 수, 도착 지연, 같은 프레임 건너뜀."""
import json
import math

import pandas as pd

from . import align
from .common import percentiles


def send_gaps(sent: pd.DataFrame) -> pd.DataFrame:
    """시행 구간의 보낸 보정 사이. 초는 엔진과 같은 식인 since_adj_s다(data_schema.md 규칙 5). 프레임은 frame 차다."""
    return pd.DataFrame({"frames": sent["frame"].diff().iloc[1:].astype(int), "seconds": sent["since_adj_s"].iloc[1:]})


def arrival(sent: pd.DataFrame, judge: pd.DataFrame, adjust: pd.DataFrame) -> pd.DataFrame:
    """보낸 보정마다 결정 → 전송 → 클라이언트 수신. 경과 시간은 qpc_s로 잰다(data_schema.md 규칙 4)."""
    decided = judge.drop_duplicates("client_ts").set_index("client_ts")
    received = adjust.drop_duplicates("target_ts").set_index("target_ts")
    joined = sent[sent["pending_ts"].isin(decided.index) & sent["pending_ts"].isin(received.index)]
    return pd.DataFrame({"decide_qpc": decided["qpc_s"].reindex(joined["pending_ts"]).to_numpy(),
                         "send_qpc": joined["qpc_s"].to_numpy(),
                         "recv_qpc": received["qpc_s"].reindex(joined["pending_ts"]).to_numpy(),
                         "decide_frame": decided["frame"].reindex(joined["pending_ts"]).to_numpy(),
                         "send_frame": joined["frame"].to_numpy()})


def trip_times(sent: pd.DataFrame, moves: pd.DataFrame, adjust: pd.DataFrame) -> pd.Series:
    """보낸 보정마다 그 대상 이동의 클라이언트 송신 → 그 보정의 클라이언트 수신(ms). 왕복 경로 전체이고 클라이언트 qpc_s로 잰다."""
    send_qpc = moves.drop_duplicates("ts").set_index("ts")["qpc_s"]  # 같은 ts의 첫 행이 New다. 뒤 행은 Old 재전송이다
    recv_qpc = adjust.drop_duplicates("target_ts").set_index("target_ts")["qpc_s"]
    return ((recv_qpc.reindex(sent["pending_ts"]) - send_qpc.reindex(sent["pending_ts"])) * 1e3).dropna()


def trip_metrics(run, sent: pd.DataFrame, rtt_ms: float) -> dict:
    """H4 ③의 지표. 초과 = 평균 − 그 회차의 실측 왕복. 호스트 프레임 수로도 낸다."""
    trip = trip_times(sent, run.table("client_cli_send"), run.table("client_cli_adjust"))
    if trip.empty:
        return {"trip_pairs": 0}
    excess = float(trip.mean()) - rtt_ms
    return {"trip_pairs": len(trip), "trip_mean_ms": float(trip.mean()), "trip_excess_ms": excess, "trip_excess_frames": excess * float(run.args["host_fps"]) / 1000}


def metrics(run, rtt_ms: float) -> dict:
    send = run.trial("host_srv_send")
    if send is None:
        return {}
    sent = send[send["result"] == "corr_sent"].reset_index(drop=True)
    judge = run.trial("host_srv_judge")
    out = {"skipped_share": float((judge["result"] == "skipped_delay_bounds").mean()) if len(judge) else math.nan}
    if len(sent) < 2:
        return out
    out |= trip_metrics(run, sent, rtt_ms)
    gaps = send_gaps(sent)
    histogram = {int(k): int(v) for k, v in gaps["frames"].value_counts().sort_index().items()}
    times = arrival(sent, run.table("host_srv_judge"), run.table("client_cli_adjust"))
    out |= {"gap_s_mean": float(gaps["seconds"].mean()), "gap_s_min": float(gaps["seconds"].min()),
            "gap_frames_mean": float(gaps["frames"].mean()), "gap_frames_median": float(gaps["frames"].median()),
            "gap_frames_hist": json.dumps(histogram), "arrival_pairs": len(times), "arrival_unpaired": len(sent) - len(times)}
    if times.empty:
        return out
    decide_ms = (times["recv_qpc"] - times["decide_qpc"]) * 1e3
    host_frame = run.table("host_frame")
    aligned = (align.to_server_world(times["recv_qpc"], host_frame) - align.to_server_world(times["decide_qpc"], host_frame)) * 1e3
    out |= {"arrival_mean_ms": float(decide_ms.mean()), "arrival_send_mean_ms": float(((times["recv_qpc"] - times["send_qpc"]) * 1e3).mean()),
            "arrival_aligned_diff_max_ms": float((aligned - decide_ms).abs().max()),
            "decide_send_same_frame": int((times["decide_frame"] == times["send_frame"]).sum())}
    return out | percentiles(decide_ms.tolist(), "arrival_ms")
