"""클라이언트 qpc_s를 서버 world_s로 바꾼다. 호스트 frame 표가 기준이다(data_schema.md)."""
import numpy as np
import pandas as pd

from .reuse import run_stats


def to_server_world(qpc, host_frame: pd.DataFrame) -> np.ndarray:
    return np.interp(qpc, host_frame["qpc_s"], host_frame["world_s"])


def out_of_range(qpc, host_frame: pd.DataFrame) -> int:
    """np.interp는 범위 밖을 끝 값으로 채운다. 그런 행의 수를 따로 낸다."""
    values = np.asarray(qpc)
    return int(((values < host_frame["qpc_s"].iloc[0]) | (values > host_frame["qpc_s"].iloc[-1])).sum())


def check(run) -> dict:
    """정렬 오차 검사. 호스트 사건은 자기 world_s로, 클라이언트 수신은 RPC로 받은 서버 world_s로 대조한다."""
    host_frame = run.table("host_frame")
    host_event = run.table("host_event").set_index("event")
    client_event = run.table("client_event").set_index("event")
    offset = run_stats.qpc_world_offset(run.dir, "host")
    event_error = [(to_server_world(host_event.loc[name, "qpc_s"], host_frame) - host_event.loc[name, "world_s"]) * 1e3
                   for name in ("trial_start_send", "trial_end_send")]
    oneway = [(to_server_world(client_event.loc[name, "qpc_s"], host_frame) - client_event.loc[name, "value"]) * 1e3
              for name in ("trial_start_recv", "trial_end_recv")]
    gaps = run_stats.alignment(run.dir)
    return {"align_qpc_increasing": bool((host_frame["qpc_s"].diff().dropna() > 0).all()),
            "align_offset_spread_ms": offset["max_ms"] - offset["min_ms"],
            "align_host_event_error_ms": float(np.max(np.abs(event_error))),
            "align_oneway_start_ms": float(oneway[0]), "align_oneway_end_ms": float(oneway[1]),
            "align_start_rpc_ms": gaps["start_host_to_client_ms"], "align_end_rpc_ms": gaps["end_host_to_client_ms"],
            "align_report_rpc_ms": gaps["report_client_to_host_ms"],
            "align_client_out_of_range": out_of_range(run.table("client_frame")["qpc_s"], host_frame)}
