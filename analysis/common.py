"""모든 블록이 쓰는 지표: 실제 왕복 지연, 누적 오차, 프레임 통계, 포그라운드."""
import math
import statistics

import numpy as np
import pandas as pd

from .reuse import run_stats

SLOW_FRAME_30FPS_S = 0.05
# 실측 왕복의 높은 무리(약 한 프레임 큰 회차): 같은 (설정 왕복, 호스트 fps) 안 최솟값보다 이만큼 넘게 크다.
# tools/s8_tables.py, tools/s10_summary.py와 같은 값이다. 판정에는 쓰지 않는다(그림 표지와 민감도 절, S11).
CLUSTER_GAP_MS = 8.0


def rtt(run) -> dict:
    """클라이언트 net 표, 시행 구간 전체. 왕복이다."""
    net = run.trial("client_net")
    exact = net["exact_ping_ms"]
    return {"rtt_ms": float(exact.median()), "rtt_mean_ms": float(exact.mean()), "rtt_min_ms": float(exact.min()),
            "rtt_max_ms": float(exact.max()), "avg_lag_median_ms": float(net["avg_lag_s"].median() * 1e3),
            "host_rtt_ms": float(run.trial("host_net")["exact_ping_ms"].median())}


def frames(run) -> dict:
    out = {}
    for role in ("host", "client"):
        stats = run_stats.frame_stats(run.dir, role)
        out |= {f"{role}_fps": stats["mean_fps"], f"{role}_frame_median_ms": stats["real_delta_ms_median"],
                f"{role}_frame_p95_ms": stats["real_delta_ms_p95"], f"{role}_frame_max_ms": stats["real_delta_ms_max"],
                f"{role}_over_25ms": stats["over_25ms"]}
    # 호스트 30 fps는 프레임이 33 ms라 25 ms 규칙을 못 쓴다. 다시 측정 규칙(docs/criteria.yaml)의 프레임 1.5배 값이다.
    out["host_over_50ms"] = int((run.trial("host_frame")["real_delta_s"].iloc[1:] > SLOW_FRAME_30FPS_S).sum())
    return out


def phase(run) -> dict:
    """클라이언트 프레임 시각 − 직전 호스트 프레임 시각을 주기(호스트 프레임)로 접은 원형 평균. 집중도 1이면 시행 내내 위상이 같다."""
    host, client = run.trial("host_frame")["qpc_s"].to_numpy(), run.trial("client_frame")["qpc_s"].to_numpy()
    period = 1000 / float(run.args["host_fps"])
    index = np.searchsorted(host, client) - 1
    delta = (client[index >= 0] - host[index[index >= 0]]) * 1e3
    turn = np.exp(2j * np.pi * (delta % period) / period)
    edge = lambda part: float(np.angle(part.mean()) % (2 * np.pi) / (2 * np.pi) * period)  # noqa: E731
    mean = edge(turn)
    return {"phase_ms": mean, "phase_conc": float(abs(turn.mean())), "phase_first_ms": edge(turn[:300]), "phase_last_ms": edge(turn[-300:]),
            "phase_to_zero_ms": min(mean, period - mean)}


def left_ratio(record: dict) -> float:
    """시행 중 클라이언트가 아닌 프로세스가 앞에 있던 표본의 비율. 표본은 1초 간격이다.
    S4부터는 manifest의 `samples`, `client_samples` 개수로 센다. 그 전 회차는 `during`의 역할이 한 종류일 때만 값을 알고, 섞이면 NaN이다."""
    if record.get("samples"):
        return 1 - record["client_samples"] / record["samples"]
    roles = {role for _, role in record.get("during") or []}
    if not roles or (len(roles) > 1 and "client" in roles):
        return math.nan
    return 0.0 if roles == {"client"} else 1.0


def foreground(run) -> dict:
    """manifest의 1초 표본. 시행 중 클라이언트 말고 다른 프로세스가 앞에 있었는지 본다. 지표에서 빼지 않고 표시만 한다."""
    record = run.manifest.get("foreground") or {}
    during = record.get("during") or []
    return {"fg_during": " ".join(sorted(name for name, _ in during)),
            "fg_left_client": any(role != "client" for _, role in during), "fg_left_ratio": left_ratio(record)}


def position_error(move: pd.DataFrame) -> pd.DataFrame:
    """처리된 NewMove마다 보고 위치와 서버 처리 뒤 위치의 차이. 같은 client_ts의 값이다."""
    new = move[(move["move_type"] == "New") & (move["result"] == "processed")]
    report = new[[f"client_loc_{axis}" for axis in "xyz"]].to_numpy()
    server = new[[f"server_loc_after_{axis}" for axis in "xyz"]].to_numpy()
    return pd.DataFrame({"frame": new["frame"].to_numpy(), "client_ts": new["client_ts"].to_numpy(),
                         "error_cm": np.linalg.norm(server - report, axis=1)})


def capsule_radius(run) -> float:
    return float(run.info("host")["capsule_radius_cm"])


def error_series(run) -> pd.DataFrame:
    """시간에 따른 누적 오차. 수신 행이므로 시각은 frame으로 frame 표에 붙인다(data_schema.md 규칙 2, 3)."""
    series = position_error(run.trial("host_srv_move"))
    world = run.table("host_frame").set_index("frame")["world_s"]
    series.insert(0, "server_world_s", series["frame"].map(world))
    return series.assign(error_ratio=series["error_cm"] / capsule_radius(run))


def error_metrics(run) -> dict:
    if not run.instrumented:
        return {}
    values = position_error(run.trial("host_srv_move"))["error_cm"].tolist()
    if not values:
        return {}
    radius = capsule_radius(run)
    p95 = run_stats.percentile(values, 0.95)
    return {"error_mean_cm": statistics.mean(values), "error_p95_cm": p95, "error_max_cm": max(values),
            "error_mean_ratio": statistics.mean(values) / radius, "error_p95_ratio": p95 / radius,
            "error_max_ratio": max(values) / radius}


def percentiles(values: list[float], prefix: str) -> dict:
    """중앙, 95%, 최대. S3 표와 맞추려고 run_stats.percentile을 쓴다."""
    if not values:
        return {f"{prefix}_median": math.nan, f"{prefix}_p95": math.nan, f"{prefix}_max": math.nan}
    return {f"{prefix}_median": run_stats.percentile(values, 0.5), f"{prefix}_p95": run_stats.percentile(values, 0.95),
            f"{prefix}_max": max(values)}
