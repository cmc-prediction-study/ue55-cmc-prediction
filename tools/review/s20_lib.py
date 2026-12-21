"""S20 공용 읽기 함수. 원자료(Runs/<접두어>_*)만 읽는다.
판정 코드와 독립으로 계산하려고 analysis/와 tools/run_stats.py를 import하지 않고 pandas도 쓰지 않는다(csv 모듈과 numpy만).
정의는 판정 코드와 같게 했고, 같은지는 s20_values.py가 회차별로 판정 코드 출력(results/main2/per_run.csv)과 대조한다.

- 회차 묶음: Runs/<접두어>_*/ 중 _redo·_fail 폴더를 빼고 manifest.json result == ok, condition.json verdict == valid,
  host_frame.csv가 있는 회차(analysis/load.py collect와 같은 조건. analyze.py "main2_*" --exclude "*_redo*" → 190회차)
- 시행 구간: <role>_frame.csv의 trial_phase == "trial"인 frame(docs/data_schema.md "S3 표 공통")
- 타임스탬프 열(ts, target_ts, pending_ts)은 문자열 그대로 맞춘다(data_schema "S3 표 공통")
- 지표(docs/criteria.yaml metrics, 판정 코드의 함수 이름은 괄호)
  rtt_ms           클라이언트 ExactPing의 시행 구간 중앙값. 왕복이다(analysis/common.py rtt)
  gap_s_mean       시행 구간 보낸 보정(corr_sent)의 since_adj_s 평균, 첫 행 제외(analysis/h4.py send_gaps)
  corr_sent_per_min 시행 구간 corr_sent 행 수 / 시행 분(analysis/h1.py metrics)
  trip_excess_ms   보낸 보정마다 대상 이동의 클라이언트 송신 qpc → 그 보정의 클라이언트 수신 qpc(ms) 평균 − rtt_ms
                   (analysis/h4.py trip_times, trip_metrics)
  reaction_ms      입력 시작(cli_input 0→비0, 시행 구간) → cli_pose XY가 1 cm 넘게 움직인 첫 행까지, 입력 시작들의 중앙값
                   (analysis/block_e.py metrics)
"""
import csv
import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
RUNS = REPO / "Runs"


def read(run_id: str, name: str) -> list[dict]:
    """Runs/<run_id>/<name>.csv의 행(문자열 그대로)."""
    with open(RUNS / run_id / f"{name}.csv", encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def list_runs(prefix: str = "main2") -> list[dict]:
    """유효 회차와 조건 값. 조건 값은 판정 코드처럼 manifest args에서 읽는다(analysis/conditions.py condition)."""
    out = []
    for folder in sorted(RUNS.glob(prefix + "_*")):
        if not folder.is_dir() or "_redo" in folder.name or "_fail" in folder.name:
            continue
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        label = json.loads((folder / "condition.json").read_text(encoding="utf-8"))
        if manifest.get("result") != "ok" or label.get("verdict", "valid") != "valid" or not (folder / "host_frame.csv").exists():
            continue
        args = manifest["args"]
        out.append({"run_id": folder.name, "condition_id": label["condition_id"], "blocks": str(label["block"]).split(","),
                    "rep": label["rep"], "predict": label.get("predict", "cmc"), "set_rtt_ms": args["rtt_ms"],
                    "set_loss_pct": args["loss_pct"], "set_host_fps": args["host_fps"], "set_client_fps": args["client_fps"],
                    "trial_seconds": float(args["trial_seconds"])})
    return out


@lru_cache(maxsize=None)
def trial_frames(run_id: str, role: str) -> frozenset:
    return frozenset(int(row["frame"]) for row in read(run_id, f"{role}_frame") if row["trial_phase"] == "trial")


def rtt(run_id: str) -> dict:
    """실측 왕복(ms). rtt_ms = client frame 표의 시행 frame으로 자른 값(판정과 같은 자르기),
    rtt_phase_ms = net 표 자신의 trial_phase 열로 자른 값(다른 경로로 같은 구간을 자른 대조)."""
    net = read(run_id, "client_net")
    frames = trial_frames(run_id, "client")
    joined = [float(row["exact_ping_ms"]) for row in net if int(row["frame"]) in frames]
    own = [float(row["exact_ping_ms"]) for row in net if row["trial_phase"] == "trial"]
    return {"rtt_ms": float(np.median(joined)), "rtt_phase_ms": float(np.median(own)), "rtt_samples": len(joined)}


def sent_rows(run_id: str) -> list[dict]:
    """호스트 시행 구간의 보낸 보정 행(파일 순서 = 시각 순서)."""
    frames = trial_frames(run_id, "host")
    return [row for row in read(run_id, "host_srv_send") if row["result"] == "corr_sent" and int(row["frame"]) in frames]


def send_gap(run_id: str) -> dict:
    """보낸 보정 사이 간격(초). 첫 행의 since_adj_s는 시행 전 보정부터라 뺀다.
    gap_world_s_mean은 연속한 보낸 보정 행의 world_s(끝 값) 차의 평균으로, 같은 간격을 다른 열로 잰 대조다."""
    sent = sent_rows(run_id)
    since = [float(row["since_adj_s"]) for row in sent[1:]]
    world = np.diff([float(row["world_s"]) for row in sent])
    return {"gap_s_mean": float(np.mean(since)), "gap_world_s_mean": float(np.mean(world)), "gap_n": len(since)}


def corr_sent_per_min(run_id: str, trial_seconds: float) -> float:
    return len(sent_rows(run_id)) / (trial_seconds / 60)


def first_qpc(rows: list[dict], key: str) -> dict:
    """키(문자열 타임스탬프)마다 첫 행의 qpc_s. cli_send에서는 같은 ts의 첫 행이 New, 뒤 행은 Old 재전송이다."""
    out = {}
    for row in rows:
        out.setdefault(row[key], float(row["qpc_s"]))
    return out


def trip(run_id: str, rtt_ms: float) -> dict:
    """보낸 보정마다 대상 이동의 클라이언트 송신 → 그 보정의 클라이언트 수신(ms, 클라이언트 qpc). 둘 다 찾은 보정만 쓴다."""
    send = first_qpc(read(run_id, "client_cli_send"), "ts")
    recv = first_qpc(read(run_id, "client_cli_adjust"), "target_ts")
    values = [(recv[ts] - send[ts]) * 1e3 for ts in (row["pending_ts"] for row in sent_rows(run_id)) if ts in send and ts in recv]
    mean = float(np.mean(values))
    return {"trip_pairs": len(values), "trip_mean_ms": mean, "trip_excess_ms": mean - rtt_ms}


def reaction(run_id: str, threshold_cm: float) -> dict:
    """반응 지연(ms): 입력 시작마다 시작 직전 화면 위치에서 XY로 threshold_cm를 넘은 첫 cli_pose 행까지. 다음 시작 전에 안 움직이면 빈 값.
    입력 시작 = cli_input의 |move_fwd| + |move_right|가 0에서 0이 아닌 값으로 바뀐 행 중 클라이언트 시행 frame에 든 것."""
    pose = read(run_id, "client_cli_pose")
    qpc = np.array([float(row["qpc_s"]) for row in pose])
    xy = np.array([[float(row["loc_x"]), float(row["loc_y"])] for row in pose])
    frames = trial_frames(run_id, "client")
    starts, before = [], False
    for row in read(run_id, "client_cli_input"):
        active = abs(float(row["move_fwd"])) + abs(float(row["move_right"])) > 0
        if active and not before and int(row["frame"]) in frames:
            starts.append(float(row["qpc_s"]))
        before = active
    values = []
    for index, start in enumerate(starts):
        first = int(np.searchsorted(qpc, start))
        base = xy[max(first - 1, 0)]
        limit = int(np.searchsorted(qpc, starts[index + 1])) if index + 1 < len(starts) else len(qpc)
        moved = [i for i in range(first, limit) if math.dist(xy[i], base) > threshold_cm]
        values.append((qpc[moved[0]] - start) * 1e3 if moved else math.nan)
    return {"reaction_onsets": len(starts), "reaction_missing": int(np.isnan(values).sum()), "reaction_ms": float(np.nanmedian(values))}
