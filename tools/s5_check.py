"""S5 검증 표를 Markdown으로 출력한다. 반응 지연 계산은 analysis.block_e를 그대로 쓴다. .venv/Scripts/python으로 돌린다."""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from analysis import block_e, common, load, reuse  # noqa: E402

THRESHOLDS_CM = (1.0, 0.1)
ONE_WAY_BIN_MS = 5


def load_run(name: str) -> load.Run:
    return load.Run(reuse.run_stats.RUNS / name)


def pose(run: load.Run) -> pd.DataFrame:
    return run.table("client_cli_pose").rename(columns={"loc_x": "x", "loc_y": "y"})


def starts(run: load.Run) -> pd.DataFrame:
    begun = block_e.input_onsets(run.table("client_cli_input"))
    return begun[begun["frame"].isin(run.trial_frames("client"))]


def speed_before(run: load.Run, begun: pd.DataFrame) -> float:
    """입력 시작 직전 프레임의 속도 최댓값. 0이어야 측정이 유효하다."""
    table = pose(run)
    speeds = np.hypot(table["vel_x"], table["vel_y"]).to_numpy()
    index = np.searchsorted(table["qpc_s"].to_numpy(), begun["qpc_s"].to_numpy()) - 1
    return float(speeds[index].max())


def frame_steps(table: pd.DataFrame, begun: pd.DataFrame, seconds: np.ndarray) -> np.ndarray:
    """입력 프레임에서 임계값을 넘은 프레임까지의 프레임 번호 차."""
    index = np.searchsorted(table["qpc_s"].to_numpy(), begun["qpc_s"].to_numpy() + seconds - 1e-6)
    return table["frame"].to_numpy()[index] - begun["frame"].to_numpy()


def reaction_row(name: str) -> str:
    run = load_run(name)
    begun, table = starts(run), pose(run)
    frame_ms = 1000.0 / run.args["client_fps"]
    ping = common.rtt(run)["rtt_ms"]
    primary = np.array(block_e.reaction_latency(table, begun["qpc_s"], THRESHOLDS_CM[0])) * 1e3
    other = np.array(block_e.reaction_latency(table, begun["qpc_s"], THRESHOLDS_CM[1])) * 1e3
    median = float(np.nanmedian(primary))
    steps = frame_steps(table, begun, primary / 1e3)
    if run.args.get("pawn_type") == "baseline":
        passed = ping - frame_ms <= np.nanmin(primary) and np.nanmax(primary) <= ping + 3 * frame_ms
    else:
        passed = (steps == 1).all()
    return (f"| {name} | {run.args.get('pawn_type')} | {run.args['rtt_ms']} | {ping:.1f} | {len(begun)} "
            f"| {median:.1f} | {np.nanmin(primary):.1f} | {np.nanmax(primary):.1f} | {steps.min()}~{steps.max()} "
            f"| {median - ping:+.1f} | {np.nanmedian(other):.2f} | {speed_before(run, begun):.2f} "
            f"| {int(np.isnan(primary).sum())} | {'O' if passed else 'X'} |")


def paired(recv: pd.DataFrame, applied: pd.DataFrame) -> pd.DataFrame:
    """받은 상태를 서버 적용 행에 붙인다. world_s는 소수 6자리, server_world_s는 7자리라 가장 가까운 시각으로 맞춘다."""
    return pd.merge_asof(recv.sort_values("server_world_s"), applied.sort_values("world_s"), left_on="server_world_s",
                         right_on="world_s", direction="nearest", tolerance=0.001, suffixes=("_c", "_s")).dropna(subset=["seq"])


def follow_row(name: str) -> str:
    """서버 적용 위치와 클라이언트 수신, 화면 위치 대조. 지연은 왕복이 아니라 서버→클라이언트 편도다."""
    run = load_run(name)
    applied, recv, table = run.table("host_base_srv_apply"), run.table("client_base_cli_recv"), run.table("client_cli_pose")
    both = paired(recv, applied)
    same_loc = np.linalg.norm(both[["loc_x_c", "loc_y_c"]].to_numpy() - both[["loc_x_s", "loc_y_s"]].to_numpy(), axis=1)
    delay = (both["qpc_s_c"] - both["qpc_s_s"]) * 1e3
    shown = recv[recv["dropped"] == 0].groupby("frame").last().reset_index().merge(table, on="frame", suffixes=("_r", "_p"))
    shown_gap = np.hypot(shown["loc_x_r"] - shown["loc_x_p"], shown["loc_y_r"] - shown["loc_y_p"])
    shifted = np.interp(table["qpc_s"] - delay.median() / 1e3, applied["qpc_s"], applied["loc_x"])
    in_trial = table["frame"].isin(run.trial_frames("client"))
    return (f"| {name} | {len(applied)} | {len(recv)} | {len(both)} | {int(recv['dropped'].sum())} "
            f"| {int(applied['dropped_total'].max())} | {same_loc.max():.4f} | {shown_gap.max():.4f} "
            f"| {np.abs(table['loc_x'][in_trial] - shifted[in_trial]).max():.2f} |")


def one_way(run: load.Run) -> tuple[pd.Series, pd.Series]:
    """(클라이언트→서버, 서버→클라이언트) 편도 ms. 행을 쓰는 시각의 차라 프레임 대기가 들어 있다. 시행 구간만 본다."""
    frames = run.trial_frames("client")
    if run.table("host_base_srv_apply") is not None:
        applied = run.table("host_base_srv_apply")
        fresh = applied[applied["received_this_frame"] > 0]
        recv = run.table("client_base_cli_recv")
        recv = recv[recv["frame"].isin(frames)]
        both = paired(recv, applied)
        return (fresh["recv_qpc_s"] - fresh["client_qpc_s"]) * 1e3, (both["qpc_s_c"] - both["qpc_s_s"]) * 1e3
    sent = run.table("client_cli_send")
    sent = sent[(sent["move_type"] == "New") & sent["frame"].isin(frames)]
    moved = run.table("host_srv_move")
    moved = moved[moved["move_type"] == "New"]
    up = sent.merge(moved, left_on="ts", right_on="client_ts", suffixes=("_c", "_s"))
    answered = run.table("host_srv_send")
    answered = answered[answered["result"].isin(("ack_sent", "corr_sent"))]
    resp = run.table("client_cli_resp")
    down = answered.merge(resp[resp["frame"].isin(frames)], left_on="pending_ts", right_on="target_ts", suffixes=("_s", "_c"))
    return (up["qpc_s_s"] - up["qpc_s_c"]) * 1e3, (down["qpc_s_c"] - down["qpc_s_s"]) * 1e3


def bins(values: pd.Series) -> str:
    """5 ms 칸으로 나눈 분포. 5% 이상인 칸만 적는다. 프레임 단위로 갈리면 16.7 ms 간격의 봉우리로 보인다."""
    counts = (values / ONE_WAY_BIN_MS).round().astype(int).value_counts(normalize=True).sort_index()
    return " ".join(f"{index * ONE_WAY_BIN_MS}:{share * 100:.0f}%" for index, share in counts.items() if share >= 0.05)


def one_way_row(name: str) -> str:
    run = load_run(name)
    rtt = common.rtt(run)
    up, down = one_way(run)
    return (f"| {name} | {run.manifest.get('predict', 'cmc')} | {run.args['rtt_ms']} | {rtt['rtt_ms']:.1f} | {rtt['host_rtt_ms']:.1f} "
            f"| {up.quantile(.05):.1f} / {up.median():.1f} / {up.quantile(.95):.1f} | {bins(up)} "
            f"| {down.quantile(.05):.1f} / {down.median():.1f} / {down.quantile(.95):.1f} | {bins(down)} "
            f"| {up.median() + down.median():.1f} |")


def curve(run: load.Run) -> tuple[float, float, float]:
    """(최고 속도, 0→최고까지 초의 중앙, 최고→0까지 초의 중앙). 클라이언트 화면 값."""
    table = run.trial("client_cli_pose")
    speed = np.hypot(table["vel_x"], table["vel_y"]).to_numpy()
    qpc = table["qpc_s"].to_numpy()
    top = float(speed.max())
    rises, falls = [], []
    for i in np.flatnonzero((speed[1:] > 0) & (speed[:-1] == 0)):
        reached = np.flatnonzero(speed[i:] >= top - 0.5)
        if len(reached):
            rises.append(qpc[i + reached[0]] - qpc[i])
    for i in np.flatnonzero((speed[1:] < top - 0.5) & (speed[:-1] >= top - 0.5)):
        stopped = np.flatnonzero(speed[i:] == 0)
        if len(stopped):
            falls.append(qpc[i + stopped[0]] - qpc[i])
    return top, float(np.median(rises)), float(np.median(falls))


def rules_row(name: str) -> str:
    run = load_run(name)
    info = run.info("host")
    top, rise, fall = curve(run)
    keys = ("max_walk_speed", "max_acceleration", "braking_deceleration", "ground_friction", "braking_friction_factor",
            "capsule_radius_cm", "capsule_half_height_cm")
    return f"| {name} | {info['pawn_type']} | " + " | ".join(info[key] for key in keys) + f" | {top:.2f} | {rise:.3f} | {fall:.3f} |"


def pose_row(name: str) -> str:
    """캐릭터 회차: cli_pose와 같은 프레임 cli_send 끝 위치의 차이. 모든 회차: 새 표의 world_s 종류."""
    run = load_run(name)
    role_tables = [("client", "cli_pose"), ("client", "base_cli_send"), ("client", "base_cli_recv"), ("host", "base_srv_apply")]
    world = {table: reuse.run_stats.s3_world_s(run.dir, role, table) for role, table in role_tables}
    send = run.table("client_cli_send")
    gap = ""
    if send is not None:
        new = send[send["move_type"] == "New"].groupby("frame").last().reset_index()
        both = new.merge(run.table("client_cli_pose"), on="frame")
        distance = np.linalg.norm(both[["saved_end_loc_x", "saved_end_loc_y"]].to_numpy() - both[["loc_x", "loc_y"]].to_numpy(), axis=1)
        gap = f"{distance.max():.4f}"
    marks = ", ".join(f"{table} {item[item['expected']]}/{item['rows']}" for table, item in world.items() if item["rows"])
    return f"| {name} | {gap} | {marks} |"


TABLES = {
    "reaction": ("| 회차 | 폰 | 설정 왕복(ms) | 실측 왕복 중앙(ms) | 시작 수 | 1 cm 중앙(ms) | 최소 | 최대 | 프레임 번호 차 | 중앙 − 실측 왕복 | 0.1 cm 중앙(ms) | 시작 직전 속도 최대(cm/s) | 못 움직임 | 범위 |",
                 "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|", reaction_row),
    "follow": ("| 회차 | 서버 행 | 수신 행 | 짝 | 버린 상태 | 버린 입력 | 서버·수신 위치 차 최대(cm) | 수신·화면 위치 차 최대(cm) | 지연 뺀 X 차 최대(cm) |",
               "|---|---|---|---|---|---|---|---|---|", follow_row),
    "oneway": ("| 회차 | 폰 | 설정 왕복(ms) | 왕복 클라이언트(ms) | 왕복 호스트(ms) | 클→서 편도 5/50/95(ms) | 클→서 분포 | 서→클 편도 5/50/95(ms) | 서→클 분포 | 편도 중앙 합(ms) |",
               "|---|---|---|---|---|---|---|---|---|---|", one_way_row),
    "rules": ("| 회차 | 폰 | 최고 속도 값 | 가속 | 제동 | 마찰 | 마찰 계수 | 반지름 | 반높이 | 실측 최고(cm/s) | 0→최고(초) | 최고→0(초) |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|", rules_row),
    "pose": ("| 회차 | cli_pose·cli_send 차 최대(cm) | world_s 맞음/행 |", "|---|---|---|", pose_row),
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in TABLES:
        parser.add_argument(f"--{name}", nargs="+", default=[], metavar="RUN")
    args = parser.parse_args()
    for name, (head, rule, row) in TABLES.items():
        if getattr(args, name):
            print(head, rule, *[row(run) for run in getattr(args, name)], "", sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
