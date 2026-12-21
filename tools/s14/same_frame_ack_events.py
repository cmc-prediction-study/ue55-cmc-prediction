"""S14 보충: 같은 프레임 보정·ack 사건 표(판정 아님, 읽기만). S14 확인 답(2026-11-16)의 사건 101개를 회차 기록에서 하나씩 푼다.
.venv/Scripts/python tools/s14/same_frame_ack_events.py → results/main2/s14/same_frame_ack_events.csv

사건 = 시행 구간 재실행 프레임(`cli_replay`)에서 그 프레임 마지막 보정(`cli_adjust` found = 1)의 saved_after − 재실행 직전 저장 이동 수(replay_count) > 0.
즉 보정을 받은 같은 클라이언트 프레임에서 그 뒤에 처리한 ack가 저장 이동을 지운 프레임이다(tools/s14/extract.py lost_moves와 같은 정의).
열:
- frame: 사건이 난 클라이언트 프레임. lost: 지워진 저장 이동 수
- tc, ta: 그 프레임 마지막 보정의 대상 타임스탬프, 그 보정 뒤에 처리한 ack의 대상 타임스탬프
- sent_frames_apart: 클라이언트가 ta를 보낸 프레임 − tc를 보낸 프레임(`cli_send`)
- replay_between: tc를 보낸 프레임 < r ≤ ta를 보낸 프레임인 재실행 프레임 r의 수(앞선 보정을 받아 재실행한 횟수)
- judge_c, err_c / judge_a, err_a: 호스트 판정 결과와 판정 오차 cm(`srv_judge`)
- host_gap_frames: 호스트가 ack를 보낸 프레임 − 보정을 보낸 프레임(`srv_send`). ack_since_s, corr_since_s: 그 행의 since_ack_s, since_adj_s
- down_c_ms, down_a_ms: 호스트 송신(`srv_send` qpc) → 클라이언트 수신(`cli_resp` qpc), down_diff_ms = 그 차, recv_gap_us: 두 응답을 처리한 qpc 차
- c_upper, a_upper: 그 하행 시간이 그 회차 하행 시간 1% 값보다 8.3 ms 넘게 큰가(짝은 tools/s14/extract.py pair_times = envstats.paths와 같음)
- client_dt_ms: 사건 프레임의 클라이언트 real_delta_s. acks_in_frame: 그 보정 뒤 같은 프레임에 처리한 ack 수. rtt_ms: per_run.csv 실측 왕복"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "tools" / "s14"))
import extract  # noqa: E402
from analysis.load import Run  # noqa: E402

FRAME_MS = 1000 / 60
OUT = REPO / "results" / "main2" / "s14" / "same_frame_ack_events.csv"


def events(run: Run, item) -> list[dict]:
    replay_t = run.trial("client_cli_replay")
    adjust = run.table("client_cli_adjust")
    last = adjust[adjust["found"] == 1].sort_values("qpc_s").groupby("batch_seq").last()
    head = last.reindex(replay_t["batch_seq"].to_numpy())
    lost = head["saved_after"].to_numpy(float) - replay_t["replay_count"].to_numpy(float)
    if not (lost > 0).any():
        return []
    resp = run.table("client_cli_resp")
    send_c = run.table("client_cli_send").drop_duplicates("ts").set_index("ts")
    srv = run.table("host_srv_send")
    srv_resp = srv[srv["result"].isin(["ack_sent", "corr_sent"])].drop_duplicates("pending_ts").set_index("pending_ts")
    judge = run.table("host_srv_judge").drop_duplicates("client_ts").set_index("client_ts")
    replay_all = np.sort(run.table("client_cli_replay")["frame"].to_numpy())
    cframe = run.table("client_frame").set_index("frame")["real_delta_s"]
    down_p1 = float(np.percentile(extract.pair_times(run.dir)["down_ms"], 1))
    rows = []
    for i in np.flatnonzero(lost > 0):
        f = int(replay_t["frame"].iloc[i])
        adj_q = float(head["qpc_s"].iloc[i])
        tc = last.loc[replay_t["batch_seq"].iloc[i], "target_ts"]
        acks = resp[(resp["frame"] == f) & (resp["kind"] == "ack") & (resp["qpc_s"] > adj_q)].sort_values("qpc_s")
        ta = acks["target_ts"].iloc[-1]
        fc, fa = int(send_c.loc[tc, "frame"]), int(send_c.loc[ta, "frame"])
        between = replay_all[(replay_all > fc) & (replay_all <= fa)]
        rc = resp[(resp["target_ts"] == tc) & (resp["frame"] == f)]["qpc_s"].iloc[0]
        ra = acks["qpc_s"].iloc[-1]
        d_c = (rc - srv_resp.loc[tc, "qpc_s"]) * 1e3
        d_a = (ra - srv_resp.loc[ta, "qpc_s"]) * 1e3
        rows.append({"run_id": item.run_id, "condition_id": item.condition_id, "block": item.block, "frame": f, "lost": int(lost[i]),
                     "tc": tc, "ta": ta, "sent_frames_apart": fa - fc, "replay_between": len(between),
                     "judge_c": judge.loc[tc, "result"], "err_c": float(judge.loc[tc, "loc_diff_cm"]),
                     "judge_a": judge.loc[ta, "result"], "err_a": float(judge.loc[ta, "loc_diff_cm"]),
                     "host_gap_frames": int(srv_resp.loc[ta, "frame"] - srv_resp.loc[tc, "frame"]),
                     "ack_since_s": float(srv_resp.loc[ta, "since_ack_s"]), "corr_since_s": float(srv_resp.loc[tc, "since_adj_s"]),
                     "down_c_ms": d_c, "down_a_ms": d_a, "down_diff_ms": d_c - d_a, "recv_gap_us": (ra - rc) * 1e6,
                     "c_upper": (d_c - down_p1) > FRAME_MS / 2, "a_upper": (d_a - down_p1) > FRAME_MS / 2,
                     "client_dt_ms": float(cframe.get(f, np.nan) * 1e3), "acks_in_frame": len(acks), "rtt_ms": item.rtt_ms})
    return rows


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    pr = extract.per_run()
    pr = pr[(pr["predict"] == "cmc") & (pr["replays"] > 0)]
    rows = [row for item in pr.itertuples() for row in events(Run(extract.RUNS / item.run_id), item)]
    data = pd.DataFrame(rows)
    data.to_csv(OUT, index=False, encoding="utf-8")
    print(f"사건 {len(data)}개 → {OUT.relative_to(REPO).as_posix()}")
    print(data.groupby(["block", "condition_id", "lost"]).size().unstack(fill_value=0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
