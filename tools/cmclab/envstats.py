"""S12: 회차 하나의 실행 환경 요약(판정 아님). 실행기가 회차 뒤에 불러 <회차>/env_stats.json에 쓴다.
1부(main), 3부(시험), 4부(main2) 표도 이 함수를 쓴다. 시각은 모두 qpc_s, 월드 시각은 frame 표의 끝 값(docs/data_schema.md).
고정 프레임 판단: 시행 프레임 중 |delta_s − 1/fps| < 10 ns 비율(docs/plans/S12_env_recheck.md 변경 2)."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

FIXED_TOLERANCE_S = 1e-8


def _table(run_dir: Path, name: str) -> pd.DataFrame | None:
    path = run_dir / f"{name}.csv"
    return pd.read_csv(path) if path.exists() else None


def _dist(values) -> dict:
    v = np.asarray(values, float)
    if not v.size:
        return {"n": 0}
    return {"n": int(v.size), "mean": float(v.mean()), "sd": float(v.std(ddof=1)) if v.size > 1 else 0.0,
            "p1": float(np.percentile(v, 1)), "p5": float(np.percentile(v, 5)), "median": float(np.median(v)),
            "p95": float(np.percentile(v, 95)), "p99": float(np.percentile(v, 99)), "max": float(v.max())}


def trial_frames(run_dir: Path, role: str) -> pd.DataFrame:
    frame = _table(run_dir, f"{role}_frame")
    return frame[frame["trial_phase"] == "trial"].reset_index(drop=True)


def fixed_share(run_dir: Path, role: str, fps: float) -> float:
    world = trial_frames(run_dir, role)["delta_s"].iloc[1:]
    return float((np.abs(world - 1.0 / fps) < FIXED_TOLERANCE_S).mean())


def frames(run_dir: Path, role: str, fps: float | None) -> dict:
    t = trial_frames(run_dir, role)
    real, world = t["real_delta_s"].iloc[1:], t["delta_s"].iloc[1:]
    out = {"real_ms": _dist(real * 1e3), "world_ms": _dist(world * 1e3),
           "over_25ms": int((real > 0.025).sum()), "over_50ms": int((real > 0.050).sum())}
    if fps:
        out["fps"] = fps
        out["fixed_share"] = float((np.abs(world - 1.0 / fps) < FIXED_TOLERANCE_S).mean())
    return out


def clock(run_dir: Path, role: str) -> dict:
    """(qpc − 월드)의 처음·끝 변화, 직선 기울기, 직선을 뺀 퍼짐. 양수 변화 = 월드가 실시간보다 늦어짐."""
    t = trial_frames(run_dir, role)
    offset = (t["qpc_s"] - t["world_s"]).to_numpy() * 1e3
    x = (t["qpc_s"] - t["qpc_s"].iloc[0]).to_numpy()
    slope, intercept = np.polyfit(x, offset, 1)
    residual = offset - (slope * x + intercept)
    return {"drift_ms": float(offset[-1] - offset[0]), "slope_ms_per_s": float(slope),
            "spread_ms": float(offset.max() - offset.min()), "residual_spread_ms": float(residual.max() - residual.min()),
            "span_s": float(x[-1])}


def paths(run_dir: Path) -> dict | None:
    """같은 타임스탬프의 이동 송신(클라이언트) → New 수신(호스트) → 응답 송신(ack_sent·corr_sent) → 응답 수신(클라이언트).
    짝짓기는 tools/s11_cause_h4.py와 같다(송신은 같은 ts의 첫 행). 기준 폰 회차는 표가 없어 None."""
    send, move = _table(run_dir, "client_cli_send"), _table(run_dir, "host_srv_move")
    reply, resp = _table(run_dir, "host_srv_send"), _table(run_dir, "client_cli_resp")
    if any(item is None or item.empty for item in (send, move, reply, resp)):
        return None
    trial = set(trial_frames(run_dir, "host")["frame"])
    sent = send.drop_duplicates("ts").set_index("ts")["qpc_s"]
    got = move[(move["move_type"] == "New") & move["frame"].isin(trial)]
    got = got.drop_duplicates("client_ts").set_index("client_ts")["qpc_s"]
    out = reply[reply["result"].isin(["ack_sent", "corr_sent"]) & reply["frame"].isin(trial)]
    out = out.drop_duplicates("pending_ts").set_index("pending_ts")["qpc_s"]
    back = resp.drop_duplicates("target_ts").set_index("target_ts")["qpc_s"]
    stamps = got.index.intersection(sent.index).intersection(out.index).intersection(back.index)
    up, down = (got[stamps] - sent[stamps]) * 1e3, (back[stamps] - out[stamps]) * 1e3
    hold = (out[stamps] - got[stamps]) * 1e3
    return {"pairs": int(len(stamps)), "up_ms": _dist(up), "down_ms": _dist(down), "path_ms": _dist(up + down),
            "hold_ms": _dist(hold)}


def ping(run_dir: Path) -> dict:
    out = {}
    for role in ("host", "client"):
        net = _table(run_dir, f"{role}_net")
        values = net.loc[net["trial_phase"] == "trial", "exact_ping_ms"] if net is not None else pd.Series(dtype=float)
        out[role] = {"samples": int(values.size), "median": float(values.median()) if values.size else None,
                     "min": float(values.min()) if values.size else None, "max": float(values.max()) if values.size else None,
                     "distinct": int(values.nunique())}
    return out


def moves_per_frame(run_dir: Path) -> dict | None:
    """시행 호스트 프레임마다 판정한 NewMove 수(srv_judge 행 수)의 비율. s11_cause_h4.py와 같은 계산."""
    judge = _table(run_dir, "host_srv_judge")
    if judge is None:
        return None
    frame_ids = trial_frames(run_dir, "host")["frame"]
    counts = judge[judge["frame"].isin(frame_ids)].groupby("frame").size().reindex(frame_ids, fill_value=0)
    return {"0": float((counts == 0).mean()), "1": float((counts == 1).mean()), "2+": float((counts >= 2).mean())}


def summarize(run_dir: Path) -> dict:
    fps = {role: float(_table(run_dir, f"{role}_run_info").iloc[0]["max_fps"]) for role in ("host", "client")}
    return {"frames": {role: frames(run_dir, role, fps[role]) for role in fps},
            "clock": {role: clock(run_dir, role) for role in fps},
            "paths": paths(run_dir), "ping": ping(run_dir), "moves_per_frame": moves_per_frame(run_dir)}


def write(run_dir: Path) -> dict:
    data = summarize(run_dir)
    (run_dir / "env_stats.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


def row(run_id: str, data: dict) -> dict:
    """세트 요약 CSV(Runs/<접두어>_env.csv) 한 줄."""
    frames_, clock_, path = data["frames"], data["clock"], data["paths"] or {}
    moves = data["moves_per_frame"] or {}
    out = {"run_id": run_id}
    for role in ("host", "client"):
        out |= {f"{role}_real_sd_ms": frames_[role]["real_ms"]["sd"], f"{role}_real_p99_ms": frames_[role]["real_ms"]["p99"],
                f"{role}_real_max_ms": frames_[role]["real_ms"]["max"], f"{role}_world_sd_ms": frames_[role]["world_ms"]["sd"],
                f"{role}_fixed_share": frames_[role].get("fixed_share"), f"{role}_drift_ms": clock_[role]["drift_ms"],
                f"{role}_offset_spread_ms": clock_[role]["spread_ms"]}
    out |= {"exact_ping_client_ms": data["ping"]["client"]["median"], "path_median_ms": (path.get("path_ms") or {}).get("median"),
            "up_median_ms": (path.get("up_ms") or {}).get("median"), "down_median_ms": (path.get("down_ms") or {}).get("median"),
            "path_pairs": path.get("pairs"), "moves_0": moves.get("0"), "moves_2plus": moves.get("2+")}
    return out
