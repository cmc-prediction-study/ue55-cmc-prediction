"""S11 원인 추적(판정 아님): H4-3b 불통과. 블록 D의 보낸 보정마다 왕복 경로를 나누고, 그 호스트 프레임에서 판정된 NewMove 수로 나눈다.
원자료와 results/main/per_run.csv를 읽기만 한다. .venv/Scripts/python tools/s11_cause_h4.py [--main results/main] → <main>/cause_h4.md
시각은 모두 같은 PC의 qpc_s다. 지연은 따로 적지 않으면 왕복이고, 설정 편도 = 설정 왕복 / 2(PktLag)."""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from analysis import conditions, h4, load  # noqa: E402


def table(head: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows], ""]


def collect(per_run: pd.DataFrame, root: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """보낸 보정마다 한 행(구간, 프레임의 판정 수, 대상 순서)과 회차마다 호스트 프레임의 NewMove 수 비율."""
    rows, frames_rows = [], []
    for r in conditions.in_block(per_run, "D").itertuples():
        run = load.Run(root / r.run_id)
        send = run.trial("host_srv_send")
        sent = send[send["result"] == "corr_sent"].reset_index(drop=True)
        judge = run.table("host_srv_judge")
        by_frame = judge.groupby("frame")["client_ts"].apply(list)
        first_send = run.table("client_cli_send").drop_duplicates("ts").set_index("ts")["qpc_s"]
        moves = run.table("host_srv_move")
        received = moves[moves["move_type"] == "New"].drop_duplicates("client_ts").set_index("client_ts")["qpc_s"]
        adjust = run.table("client_cli_adjust").drop_duplicates("target_ts").set_index("target_ts")["qpc_s"]
        trip = h4.trip_times(sent, run.table("client_cli_send"), run.table("client_cli_adjust"))  # 판정과 같은 함수
        for row in sent.itertuples():
            stamp = row.pending_ts
            if stamp not in trip.index or stamp not in received.index:
                continue
            stamps = by_frame.get(row.frame, [])
            rows.append({"run_id": r.run_id, "fps": r.set_host_fps, "set_rtt": r.set_rtt_ms, "rtt_ms": r.rtt_ms,
                         "up": (received[stamp] - first_send[stamp]) * 1e3, "server": (row.qpc_s - received[stamp]) * 1e3,
                         "down": (adjust[stamp] - row.qpc_s) * 1e3, "trip": float(trip[stamp]),
                         "moves_in_frame": min(len(stamps), 3), "target_order": stamps.index(stamp) + 1 if stamp in stamps else 0})
        trial = run.trial("host_frame")["frame"]
        counts = judge[judge["frame"].isin(trial)].groupby("frame").size().reindex(trial, fill_value=0)
        frames_rows.append({"run_id": r.run_id, "fps": r.set_host_fps, "set_rtt": r.set_rtt_ms, "0": float((counts == 0).mean()),
                            "1": float((counts == 1).mean()), "2+": float((counts >= 2).mean())})
    return pd.DataFrame(rows), pd.DataFrame(frames_rows)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, default=REPO / "results" / "main")
    parser.add_argument("--root", type=Path, default=REPO / "Runs")
    args = parser.parse_args()
    per_run = pd.read_csv(args.main / "per_run.csv")
    data, frames = collect(per_run[per_run["kind"] == "measure"], args.root)
    data["excess"] = data["trip"] - data["rtt_ms"]
    order = [(rtt, fps) for rtt in (100, 200) for fps in (60, 45, 30)]
    by_run = data.groupby(["set_rtt", "fps", "run_id"]).mean(numeric_only=True)
    cond = by_run.groupby(["set_rtt", "fps"]).mean()
    lines = ["# H4-3b 원인 추적(판정 아님)", "",
             "블록 D 30회차의 보낸 보정(시행 구간). 송신→수신(판정 H4-3의 값) = 상행(이동 첫 `cli_send` → 서버 `srv_move` New 수신 처리) + 서버(수신 처리 → 그 보정의 `srv_send`, 프레임 끝) "
             "+ 하행(`srv_send` → 첫 `cli_adjust`). 대기 = 구간 − 설정 편도(설정 왕복/2). 값은 회차 평균의 조건 평균이다. 판정 값은 `judgment.md`이고 여기 값은 원인을 찾으려는 것이다.", ""]
    lines += ["## 1. 왕복 경로의 구간(ms)", ""] + table(
        ["설정 왕복", "호스트 fps", "실측 왕복", "상행", "서버", "하행", "송신→수신", "상행 대기", "하행 대기", "송신→수신 − 실측 왕복"],
        [[rtt, fps, f"{cond.loc[(rtt, fps), 'rtt_ms']:.2f}", f"{cond.loc[(rtt, fps), 'up']:.2f}", f"{cond.loc[(rtt, fps), 'server']:.2f}",
          f"{cond.loc[(rtt, fps), 'down']:.2f}", f"{cond.loc[(rtt, fps), 'trip']:.2f}", f"{cond.loc[(rtt, fps), 'up'] - rtt / 2:.2f}",
          f"{cond.loc[(rtt, fps), 'down'] - rtt / 2:.2f}", f"{cond.loc[(rtt, fps), 'excess']:.2f}"] for rtt, fps in order])
    share = data.groupby(["set_rtt", "fps", "moves_in_frame"]).agg(n=("excess", "size"), excess=("excess", "mean")).reset_index()
    share["share"] = share["n"] / share.groupby(["set_rtt", "fps"])["n"].transform("sum")
    lines += ["## 2. 보낸 보정의 호스트 프레임에서 판정된 NewMove 수", "",
              "보정은 그 프레임에서 처음 결정된 것이 남으므로(H1 ④) 대상은 그 프레임의 첫 판정, 곧 먼저 와서 더 오래 기다린 이동이다. 송신→수신 − 실측 왕복은 보낸 보정 하나하나의 값이다.", ""]
    lines += table(["설정 왕복", "호스트 fps", "판정 수(3은 3 이상)", "보낸 보정", "비율", "송신→수신 − 실측 왕복 평균(ms)"],
                   [[int(r.set_rtt), int(r.fps), int(r.moves_in_frame), int(r.n), f"{r.share:.1%}", f"{r.excess:.2f}"]
                    for r in share.sort_values(["set_rtt", "fps", "moves_in_frame"], key=lambda s: -s if s.name == "fps" else s).itertuples()])
    first = data.groupby(["set_rtt", "fps"])["target_order"].apply(lambda s: (s == 1).mean())
    lines += [f"보정 대상이 그 프레임의 첫 판정인 비율: " + ", ".join(f"{rtt} ms·{fps} fps {first.loc[(rtt, fps)]:.1%}" for rtt, fps in order), ""]
    fr = frames.groupby(["set_rtt", "fps"])[["0", "1", "2+"]].mean()
    lines += ["## 3. 호스트 시행 프레임이 받은 NewMove 수(비율, 회차 평균)", "",
              "클라이언트 60 fps가 고르게 보내면 호스트 60 fps는 프레임마다 1개, 45 fps는 1·1·2개, 30 fps는 2개씩이다. 받은 이동이 없는 프레임에서는 보정을 보낼 수 없다"
              "(`CharacterMovementComponent.cpp:10783-10786`, 칸은 호출마다 비운다 `10894-10896`).", ""]
    lines += table(["설정 왕복", "호스트 fps", "0개", "1개", "2개 이상"], [[rtt, fps, f"{fr.loc[(rtt, fps), '0']:.1%}", f"{fr.loc[(rtt, fps), '1']:.1%}",
                                                                   f"{fr.loc[(rtt, fps), '2+']:.1%}"] for rtt, fps in order])
    one = data[data["moves_in_frame"] == 1].groupby(["set_rtt", "fps", "run_id"])["excess"].mean().groupby(["set_rtt", "fps"]).mean()
    lines += ["## 4. 판정 1개 프레임의 보정만 본 값(기술, 판정 아님)", "", "이동이 하나만 온 프레임에서 나간 보정만 모은 송신→수신 − 실측 왕복(회차 평균의 조건 평균, ms).", ""]
    lines += table(["설정 왕복", "60 fps", "45 fps", "30 fps"], [[rtt] + [f"{one.get((rtt, fps), np.nan):.2f}" for fps in (60, 45, 30)] for rtt in (100, 200)])
    (args.main / "cause_h4.md").write_text("\n".join(lines), encoding="utf-8")
    print(args.main / "cause_h4.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
