"""S14: 최종 수정본용 값 추출(새 측정 없음, 판정 아님). main2·dfixed 기록과 results/main2/만 읽는다. 11/6 측정(main)은 쓰지 않는다.
.venv/Scripts/python tools/s14/extract.py [--items 1,2,3,4] [--items 5,6]
 → results/main2/s14/{size,large_interval,loss_rtt,appendix_a,b400_r4,phase_layers}.md(.csv), s14.md
계획 docs/plans/S14_extract.md(7절 변경 1~5). 지연은 왕복, 위치 cm, 시각 비교는 qpc_s, 프레임은 frame 열(docs/data_schema.md 규칙 2~4).
회차 목록은 results/main2/per_run.csv(kind = measure, 판정과 같은 190회차). 판정 코드·기존 결과는 고치지 않고 함수만 가져다 쓴다."""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))
from analysis import common, h2  # noqa: E402
from analysis.load import Run  # noqa: E402
from cmclab import envstats  # noqa: E402
import s12_env_check  # noqa: E402

RUNS = REPO / "Runs"
MAIN2 = REPO / "results" / "main2"
OUT = MAIN2 / "s14"
RADIUS_CM = 35.0          # 190회차 모두 host run_info capsule_radius_cm = 35(per_run.csv capsule_radius_cm)
FRAME_MS = 1000 / 60
ORDER = {   # blocks.md와 같은 순서. D는 blocks.md처럼 A_mbase_a01을 D_h60_rtt100으로 함께 둔다
    "A": ["A_mlow_a005", "A_mlow_a01", "A_mlow_a02", "A_mbase_a005", "A_mbase_a01", "A_mbase_a02",
          "A_mhigh_a005", "A_mhigh_a01", "A_mhigh_a02"],
    "B": ["B_rtt0", "B_rtt50", "B_rtt100", "B_rtt200", "B_rtt400"],
    "C": ["C_l0_irregular", "C_l2_irregular", "C_l5_irregular", "C_l0_rotate", "C_l2_rotate", "C_l5_rotate",
          "C_l0_straight", "C_l2_straight", "C_l5_straight"],
    "D": ["A_mbase_a01", "D_h60_rtt200", "D_h45_rtt100", "D_h45_rtt200", "D_h30_rtt100", "D_h30_rtt200"],
}
D_ALIAS = {"A_mbase_a01": "D_h60_rtt100(= A_mbase_a01)"}


# ---- 공통 ----

def per_run() -> pd.DataFrame:
    frame = pd.read_csv(MAIN2 / "per_run.csv")
    return frame[frame["kind"] == "measure"].reset_index(drop=True)


def md_table(head, rows) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
            *["| " + " | ".join("" if c is None else str(c) for c in row) + " |" for row in rows], ""]


def cm(value, digits: int = 2) -> str:
    """'값 (캡슐 반지름 대비)'. 값이 없으면 빈칸."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    return f"{value:.{digits}f} ({value / RADIUS_CM:.3f})"


def spread(values, digits: int = 1) -> str:
    v = pd.Series(values, dtype=float).dropna()
    if v.empty:
        return ""
    return f"{v.mean():.{digits}f} ({v.min():.{digits}f}~{v.max():.{digits}f})"


def trial_start_world(run: Run) -> float:
    """호스트 trial_start_send의 서버 월드 시각(srv_inject.elapsed_s와 같은 기준)."""
    event = run.table("host_event")
    return float(event.loc[event["event"] == "trial_start_send", "world_s"].iloc[0])


def f32_gt(a, b) -> np.ndarray:
    """엔진의 float 비교 a > b. CSV 값은 float를 %.9g로 쓴 것이라 float32로 정확히 되돌아간다."""
    return np.asarray(a, dtype=np.float32) > np.asarray(b, dtype=np.float32)


def write(name: str, lines: list[str], data: pd.DataFrame | None = None) -> list[str]:
    (OUT / f"{name}.md").write_text("\n".join(lines), encoding="utf-8")
    if data is not None:
        data.to_csv(OUT / f"{name}.csv", index=False, encoding="utf-8")
    return lines


# ---- 1. 보정의 크기 ----

def blocks_md_error_max() -> dict[str, str]:
    """blocks.md 표의 '누적 오차 최대(cm)' 칸(조건 → 문자열 그대로). A~C 표에만 있다."""
    out, head = {}, None
    for line in (MAIN2 / "blocks.md").read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            head = None
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if head is None:
            head = cells
        elif not set(cells[0]) <= set("-") and "누적 오차 최대(cm)" in head:
            out.setdefault(cells[0].strip("`"), cells[head.index("누적 오차 최대(cm)")])
    return out


def pose_check(run: Run, replay: pd.DataFrame) -> tuple[int, int]:
    """재실행 프레임의 첫 보정 직전 위치(before_loc)가 직전 프레임에 그린 위치(cli_pose)와 같은지(0.01 cm 안)."""
    adjust = run.table("client_cli_adjust")
    first = adjust[adjust["found"] == 1].sort_values("qpc_s").groupby("batch_seq").first()
    pose = run.table("client_cli_pose").drop_duplicates("frame").set_index("frame")[["loc_x", "loc_y", "loc_z"]]
    head = first.reindex(replay["batch_seq"].to_numpy())
    before = head[["before_loc_x", "before_loc_y", "before_loc_z"]].to_numpy(float)
    shown = pose.reindex(head["frame"].to_numpy() - 1).to_numpy(float)
    distance = np.linalg.norm(before - shown, axis=1)
    return int((distance < 0.01).sum()), len(distance)


def lost_moves(run: Run, replay: pd.DataFrame) -> pd.DataFrame:
    """재실행 프레임마다 마지막 보정 뒤 같은 프레임에서 ack가 지운 저장 이동 수.
    lost = 마지막 보정의 saved_after − 재실행 직전 저장 이동 수(replay_count). acks_after = 같은 프레임에서 그 보정 뒤에 처리한 ack 응답 수."""
    adjust = run.table("client_cli_adjust")
    last = adjust[adjust["found"] == 1].sort_values("qpc_s").groupby("batch_seq").last()
    head = last.reindex(replay["batch_seq"].to_numpy())
    out = pd.DataFrame({"frame": replay["frame"].to_numpy(), "adjust_qpc": head["qpc_s"].to_numpy(float),
                        "lost": head["saved_after"].to_numpy(float) - replay["replay_count"].to_numpy(float)})
    resp = run.table("client_cli_resp")
    acks = resp.loc[resp["kind"] == "ack", ["frame", "qpc_s"]]
    pairs = out.reset_index().merge(acks, on="frame", how="left")
    after = (pairs["qpc_s"] > pairs["adjust_qpc"]).groupby(pairs["index"]).sum()
    out["acks_after"] = after.reindex(out.index, fill_value=0).to_numpy()
    # 되돌림 = 지워진 이동이 있던 재실행 바로 다음 재실행(그때 받은 보정은 서버가 지워짐을 보기 전에 정한 것이다)
    order = np.argsort(out["frame"].to_numpy(), kind="stable")
    previous = np.zeros(len(out), dtype=bool)
    previous[order[1:]] = out["lost"].to_numpy()[order[:-1]] > 0
    out["after_lost"] = previous
    return out


def item1(pr: pd.DataFrame) -> list[str]:
    reported = blocks_md_error_max()
    rows = []
    for block, names in ORDER.items():
        for name in names:
            part = pr[pr["condition_id"] == name]
            cum, sent_err, screen, lost = [], [], [], []
            cum_med, screen_med = [], []
            n_sent = n_missing = pose_ok = pose_total = 0
            for run_id in part["run_id"]:
                run = Run(RUNS / run_id)
                error = common.position_error(run.trial("host_srv_move"))["error_cm"].to_numpy(float)
                cum.append(error)
                cum_med.append(float(np.median(error)))
                send = run.trial("host_srv_send")
                sent = send[send["result"] == "corr_sent"]
                n_sent += len(sent)
                judged = run.table("host_srv_judge").drop_duplicates("client_ts").set_index("client_ts")["loc_diff_cm"]
                values = judged.reindex(sent["pending_ts"].to_numpy())
                n_missing += int(values.isna().sum())
                sent_err.append(values.dropna().to_numpy(float))
                table = h2.replay_table(run)
                if table is None:
                    continue
                screen.append(table["screen_cm"].to_numpy(float))
                screen_med.append(float(table["screen_cm"].median()))
                lost.append(lost_moves(run, table).assign(screen_cm=table["screen_cm"].to_numpy(float)))
                ok, total = pose_check(run, table)
                pose_ok += ok
                pose_total += total
            cum_all = np.concatenate(cum)
            sent_all = np.concatenate(sent_err) if sent_err else np.array([])
            screen_all = np.concatenate(screen) if screen else np.array([])
            lost_all = pd.concat(lost, ignore_index=True) if lost else pd.DataFrame(columns=["lost", "acks_after", "screen_cm"])
            hit = lost_all[lost_all["lost"] > 0]
            kept = lost_all[lost_all["lost"] <= 0]
            clean = kept[~kept["after_lost"].astype(bool)] if len(kept) else kept
            cum_max_csv = float(part["error_max_cm"].max())
            screen_max_csv = float(part["screen_cm_max"].max()) if n_sent else math.nan
            source = "blocks.md" if name in reported else "per_run.csv"
            cum_max_text = reported.get(name, f"{cum_max_csv:.2f}")
            rows.append({
                "block": block, "condition": D_ALIAS.get(name, name) if block == "D" else name, "condition_id": name,
                "runs": len(part), "corr_sent": n_sent, "replay_frames": int(screen_all.size),
                "screen_median_cm": float(np.median(screen_all)) if screen_all.size else math.nan,
                "screen_max_cm": screen_max_csv, "screen_max_recomputed_cm": float(screen_all.max()) if screen_all.size else math.nan,
                "sent_error_median_cm": float(np.median(sent_all)) if sent_all.size else math.nan,
                "sent_error_max_cm": float(sent_all.max()) if sent_all.size else math.nan, "sent_error_unmatched": n_missing,
                "cum_median_cm": float(np.median(cum_all)), "cum_moves": int(cum_all.size),
                "cum_max_cm": float(cum_max_text), "cum_max_source": source, "cum_max_per_run_csv_cm": cum_max_csv,
                "cum_max_recomputed_cm": float(cum_all.max()),
                "cum_run_median_min_cm": min(cum_med), "cum_run_median_max_cm": max(cum_med),
                "screen_run_median_min_cm": min(screen_med) if screen_med else math.nan,
                "screen_run_median_max_cm": max(screen_med) if screen_med else math.nan,
                "pose_match": pose_ok, "pose_checked": pose_total,
                "lost_frames": len(hit), "lost_with_ack_after": int((hit["acks_after"] > 0).sum()),
                "kept_with_ack_after": int((kept["acks_after"] > 0).sum()),
                "lost_moves_max": int(hit["lost"].max()) if len(hit) else 0,
                "lost_moves_hist": json.dumps({int(k): int(v) for k, v in hit["lost"].value_counts().sort_index().items()}),
                "screen_max_kept_cm": float(kept["screen_cm"].max()) if len(kept) else math.nan,
                "screen_max_clean_cm": float(clean["screen_cm"].max()) if len(clean) else math.nan,
                "screen_median_after_lost_cm": float(kept.loc[kept["after_lost"].astype(bool), "screen_cm"].median()) if len(kept) and kept["after_lost"].any() else math.nan,
                "screen_max_lost_cm": float(hit["screen_cm"].max()) if len(hit) else math.nan,
                "screen_median_lost_cm": float(hit["screen_cm"].median()) if len(hit) else math.nan})
    data = pd.DataFrame(rows)
    for column in ("screen_median_cm", "screen_max_cm", "sent_error_median_cm", "cum_max_cm", "cum_median_cm"):
        data[column.replace("_cm", "_ratio")] = data[column] / RADIUS_CM
    table = []
    for r in data.itertuples():
        none = r.corr_sent == 0
        table.append([r.block, f"`{r.condition}`", r.corr_sent, "" if none else cm(r.screen_median_cm), "" if none else cm(r.screen_max_cm),
                      "" if none else cm(r.sent_error_median_cm), cm(r.cum_max_cm), r.cum_max_source])
    a_d = data[data["block"].isin(["A", "D"])]["cum_median_cm"]
    b_c = data[data["block"].isin(["B", "C"])]["cum_median_cm"]
    lines = ["# S14-1 보정의 크기(블록 A~D, 조건별)", "",
             "정의: 본 측정 main2, 조건마다 5회차 시행 구간을 합친 값. 화면상 보정 거리 = 보정을 받아 재실행한 클라이언트 프레임마다 그 프레임 첫 보정 직전 캡슐 위치(`cli_adjust.before_loc`)와 "
             "재실행 뒤 위치(`cli_replay.after_loc`)의 거리로, 그 프레임의 새 이동은 넣지 않는다. 보낸 보정의 판정 오차 = 호스트가 보낸 보정(`corr_sent`)의 대상 이동에서 서버 위치와 클라이언트 보고 위치의 차(`srv_judge.loc_diff_cm`). "
             "누적 오차 = 처리된 NewMove마다 클라이언트 보고 위치와 서버 처리 뒤 위치의 차. 모두 3차원 거리 cm, 괄호는 캡슐 반지름 35 cm 대비. 빈칸 = 보낸 보정 없음.", ""]
    lines += md_table(["블록", "조건", "보낸 보정(건)", "화면상 보정 거리 중앙 cm (대비)", "화면상 보정 거리 최대 cm (대비)",
                       "보낸 보정의 판정 오차 중앙 cm (대비)", "누적 오차 최대 cm (대비)", "누적 오차 최대 출처"], table)
    lines += [f"처리된 NewMove 전체의 누적 오차 중앙값(결정 2 (a), `size.csv` `cum_median_cm`): 블록 A·D {a_d.min():.2f}~{a_d.max():.2f} cm, "
              f"블록 B·C {b_c.min():.3f}~{b_c.max():.3f} cm.", ""]
    big = data[(data["lost_frames"] > 0) & (data["screen_max_cm"] > data["screen_max_clean_cm"] + 0.5)]
    lost_total, replay_total = int(data.drop_duplicates("condition_id")["lost_frames"].sum()), int(data.drop_duplicates("condition_id")["replay_frames"].sum())
    hist: dict[int, int] = {}
    for text in data.drop_duplicates("condition_id")["lost_moves_hist"]:
        for key, value in json.loads(text).items():
            hist[int(key)] = hist.get(int(key), 0) + int(value)
    lines += [f"화면상 보정 거리가 판정 오차보다 크게 나온 프레임: 보정을 받은 같은 프레임에서 그 뒤에 더 새 이동의 ack가 처리되어, 재실행 전에 저장 이동이 지워진 경우다. "
              f"재실행 프레임 {replay_total}개 중 {lost_total}개(지워진 이동 수별 {json.dumps(dict(sorted(hist.items())))}, 블록 D의 `A_mbase_a01` 중복 제외). "
              "지워진 이동은 다시 돌지 않아 그만큼(이동 하나 500 cm/s × 1/60 s ≈ 8.3 cm) 뒤에 놓인다. 바로 다음 재실행은 서버가 그 일을 보기 전에 정한 보정이라 거꾸로 되돌린다(되돌림). "
              "그런 프레임과 되돌림을 빼면 최대가 줄어드는 조건: "
              + ", ".join(f"`{r.condition_id}` {r.screen_max_cm:.2f} → {r.screen_max_clean_cm:.2f} cm(지워진 프레임만 빼면 {r.screen_max_kept_cm:.2f})"
                          for r in big.drop_duplicates("condition_id").itertuples())
              + ". [확인] ack는 저장 이동만 지우고 위치·재실행 표시는 건드리지 않는다(`CharacterMovementComponent.cpp:10695-10697`, `11321-11332`, `12193-12198`). "
              "보정은 대상 이동까지 지우고(`:10977`) 위치를 바꾼 뒤(`:11019`) 재실행을 예약한다(`:11068`). 재실행은 그 뒤 CMC 틱에서 남은 저장 이동만 돈다(`:1668`, `8425-8450`).", ""]
    lines += ["근거: 화면상 보정 거리는 `docs/data_schema.md:246`, `analysis/h2.py:38-42`와 같은 계산(`per_run.csv` `screen_cm_*`), 누적 오차는 `analysis/common.py:69-75`. "
              "[확인] 보정은 넷 수신 처리에서 받고(`LevelTick.cpp:1327`), 재실행이 그 프레임의 새 이동보다 먼저 돈다(`CharacterMovementComponent.cpp:1668` → `1683`). "
              f"[확인: 측정] 재실행 프레임 {int(data.drop_duplicates('condition_id')['pose_checked'].sum())}개(`A_mbase_a01` 중복 제외) 중 "
              f"{int(data.drop_duplicates('condition_id')['pose_match'].sum())}개에서 첫 보정 직전 위치가 직전 프레임에 그린 위치(`cli_pose`)와 0.01 cm 안으로 같다. "
              "[추론] 그래서 이 거리는 그 프레임 화면 이동에서 자기 이동을 뺀 값이다.", ""]
    return write("size", lines, data)


# ---- 2. 큰 보정 37건의 경과 구간 ----

BINS = ("< 0.05 s", "0.05~0.1 s", "≥ 0.1 s")


def interval_bin(since: float) -> str:
    return BINS[0] if since < 0.05 else BINS[1] if since < 0.1 else BINS[2]


def item2(pr: pd.DataFrame) -> list[str]:
    rows, causes = [], []
    for item in pr.itertuples():
        run_dir = RUNS / item.run_id
        if not (run_dir / "host_srv_send.csv").exists():
            continue
        run = Run(run_dir)
        send = run.table("host_srv_send")
        trial = run.trial_frames("host")
        large = send[send["result"].isin(["corr_sent", "corr_dropped"]) & (send["large_correction"] == 1) & send["frame"].isin(trial)]
        if large.empty:
            continue
        sent_frames = send.loc[send["result"] == "corr_sent", "frame"].to_numpy()
        judged = run.table("host_srv_judge").drop_duplicates("client_ts").set_index("client_ts")
        start = trial_start_world(run)
        # 그 회차 첫 큰 보정 앞 1초 안에 클라이언트에서 보정 뒤 같은 프레임 ack로 저장 이동이 지워진 사건(1번 lost_moves)
        replay = h2.replay_table(run)
        lost = lost_moves(run, replay)
        lost_q = replay["qpc_s"].to_numpy(float)[lost["lost"].to_numpy() > 0]
        lost_n = lost["lost"].to_numpy()[lost["lost"].to_numpy() > 0]
        first_q = float(large["qpc_s"].min())
        prior = (lost_q < first_q) & (lost_q > first_q - 1.0)
        causes.append({"run_id": item.run_id, "large": len(large), "prior_events": int(prior.sum()),
                       "prior_lost": int(lost_n[prior][-1]) if prior.any() else 0,
                       "prior_gap_s": float(first_q - lost_q[prior][-1]) if prior.any() else math.nan})
        for row in large.itertuples():
            before = sent_frames[sent_frames < row.frame]
            stamp = row.pending_ts
            rows.append({"run_id": item.run_id, "condition_id": item.condition_id, "trial_s": row.world_s - start, "frame": row.frame,
                         "pending_ts": stamp, "result": row.result, "since_adj_s": row.since_adj_s, "since_adj_text": f"{row.since_adj_s:.9g}",
                         "threshold_s": row.threshold_s, "k_frames": int(row.frame - before[-1]) if len(before) else -1,
                         "loc_diff_cm": float(judged.loc[stamp, "loc_diff_cm"]) if stamp in judged.index else math.nan,
                         "bin": interval_bin(row.since_adj_s),
                         "engine_rule_ok": bool(f32_gt(row.since_adj_s, row.threshold_s) == (row.result == "corr_sent"))})
    data = pd.DataFrame(rows)
    table = []
    for condition, group in data.groupby("condition_id", sort=False):
        cells = []
        for name in BINS:
            part = group[group["bin"] == name]
            cells.append(f"{int((part['result'] == 'corr_sent').sum())} / {int((part['result'] == 'corr_dropped').sum())}")
        table.append([f"`{condition}`", len(group), int((group["result"] == "corr_sent").sum()), int((group["result"] == "corr_dropped").sum()), *cells])
    cells = [f"{int(((data['bin'] == b) & (data['result'] == 'corr_sent')).sum())} / {int(((data['bin'] == b) & (data['result'] == 'corr_dropped')).sum())}" for b in BINS]
    table.append(["합", len(data), int((data["result"] == "corr_sent").sum()), int((data["result"] == "corr_dropped").sum()), *cells])
    edge = data[data["k_frames"] == 3].sort_values(["run_id", "trial_s"])
    edge_rows = [[f"`{r.run_id.removeprefix('main2_')}`", f"{r.trial_s:.3f}", r.frame, r.k_frames, f"`{r.since_adj_text}`", r.bin,
                  "보냄" if r.result == "corr_sent" else "버림", f"{r.loc_diff_cm:.2f}"] for r in edge.itertuples()]
    by_k = data.groupby(["k_frames", "result"]).size().unstack(fill_value=0)
    k_text = ", ".join(f"k={k}: 보냄 {int(r.get('corr_sent', 0))}·버림 {int(r.get('corr_dropped', 0))}" for k, r in by_k.iterrows())
    sent_mid = int(((data["bin"] == BINS[1]) & (data["result"] == "corr_sent")).sum())
    lines = ["# S14-2 큰 보정(15 cm 초과) 37건: 직전 보정 전송 뒤 경과별 보냄·버림", "",
             "정의: main2 190회차 시행 구간에서 호스트가 보정 칸을 처리한 호출(`srv_send`의 `corr_sent`·`corr_dropped`) 중 큰 보정(판정 오차 15 cm 초과로 `bNetworkLargeClientCorrection`이 켜진 칸). "
             "경과 = 직전에 보낸 보정(큰 보정·보통 보정 모두) 뒤 월드 시각 차 `since_adj_s`(엔진과 같은 float 식), k = 그 사이 호스트 프레임 수(60 fps). "
             "큰 보정은 경과가 0.05 s를 넘으면 보낸다(보통 보정은 0.1 s).", ""]
    lines += md_table(["조건", "큰 보정", "보냄", "버림", f"{BINS[0]} 보냄 / 버림", f"{BINS[1]} 보냄 / 버림", f"{BINS[2]} 보냄 / 버림"], table)
    lines += ["경계(k = 3프레임, 경과가 0.05 s와 µs 차) 행 그대로:", ""]
    lines += md_table(["회차", "시행 시각 s", "호스트 frame", "k", "`since_adj_s`", "구간", "결과", "판정 오차 cm"], edge_rows)
    causes = pd.DataFrame(causes)
    with_event = causes[causes["prior_events"] > 0]
    lines += [f"k별: {k_text}. 0.05~0.1 s 구간에서 보낸 큰 보정 {sent_mid}건은 보통 보정 임계(0.1 s)였다면 버려졌을 전송이다. "
              f"엔진 규칙(경과 > 임계면 보냄)과 어긋난 행 {int((~data['engine_rule_ok']).sum())}건.", "",
              f"큰 보정 앞 1초 안에 클라이언트가 보정을 받은 같은 프레임에서 더 새 이동의 ack로 저장 이동이 지워진 사건(1번 `size.md`): "
              + ", ".join(f"`{r.run_id.removeprefix('main2_')}` " + (f"지워진 이동 {r.prior_lost}개, 그 회차 첫 큰 보정 칸 처리(`srv_send`) {r.prior_gap_s:.3f} s 앞" if r.prior_events else "없음")
                          for r in causes.itertuples())
              + f". 큰 보정 {len(data)}건 중 {int(with_event['large'].sum())}건이 그런 사건 뒤에 났다.", "",
              "근거: [확인] 큰 보정 임계 = min(0.05, 0.1) = 0.05 s(`CharacterMovementComponent.cpp:693`, `10809-10811`), 15 cm(`:694`, `10310`), "
              "비교는 float 경과 > 임계이고 보내면 기준 시각을 바꾼다(`:10788`, `10814-10816`). 경계는 `< 0.05`, `0.05 이상 0.1 미만`, `0.1 이상`이다. "
              "`since_adj_s`는 float 차라 0.05·0.1과 float 임계 사이의 값을 가질 수 없어 엔진의 엄격 비교와 같은 결과다(계획 해석 4). 행 전부는 `large_interval.csv`.", ""]
    return write("large_interval", lines, data)


# ---- 3. 블록 C 손실별 실측 왕복과 qpc 경로 시간 ----

INPUTS = ("irregular", "rotate", "straight")


def item3(pr: pd.DataFrame) -> list[str]:
    data, _ = s12_env_check.loss(pr, RUNS)      # S12 1부 3.1절(main)과 같은 함수
    data["ping_vs_per_run_ms"] = data["exact_ping_client"] - data["rtt_ms"]
    # 경로 층(6번과 같은 정의, main2 CMC 회차의 같은 설정 최솟값 기준)
    cmc = pr[pr["predict"] == "cmc"].copy()
    cmc["path"] = [json.loads((RUNS / run_id / "env_stats.json").read_text(encoding="utf-8"))["paths"]["path_ms"]["median"] for run_id in cmc["run_id"]]
    base = cmc.groupby(["set_rtt_ms", "set_host_fps", "set_loss_pct"])["path"].transform("min")
    data["path_level"] = data["run_id"].map(dict(zip(cmc["run_id"], ((cmc["path"] - base) / FRAME_MS).round().astype(int))))
    rows = []
    groups = [((loss, name), data[(data["loss"] == loss) & (data["input"] == name)]) for name in INPUTS for loss in (0, 2, 5)]
    groups += [((loss, "전체"), data[data["loss"] == loss]) for loss in (0, 2, 5)]
    for (loss, name), g in groups:
        rows.append([name if name == "전체" else f"`{name}`", loss, len(g), spread(g["exact_ping_client"]), int(g["rtt_high"].sum()),
                     spread(g["path_median"]), f"{g['up_median'].mean():.1f}", f"{g['down_median'].mean():.1f}",
                     spread(g["ping_minus_path"], 2), f"{g['pairs'].mean():.0f}"])
    lines = ["# S14-3 블록 C 손실별 실측 왕복과 qpc 경로 시간", "",
             "정의: main2 블록 C 45회차(설정 왕복 100 ms, 손실은 클라이언트 송신에만). 실측 왕복 = 클라이언트 ExactPing의 시행 구간 중앙값. "
             "경로 = 같은 타임스탬프의 이동 송신→호스트 수신(상행)과 호스트 응답(ack·보정) 송신→클라이언트 수신(하행)의 합, 두 프로세스 공통의 qpc 시계로 잰 짝들의 중앙값(호스트 안 대기는 넣지 않음). "
             "차 = 실측 왕복 − 경로. 값은 5회차(전체 행은 15회차) 평균(최소~최대), 높은 무리 = 실측 왕복이 같은 설정 최솟값보다 8 ms 넘게 큰 회차.", ""]
    lines += md_table(["입력", "손실 %", "회차", "실측 왕복 ms", "높은 무리", "경로 ms", "상행 ms", "하행 ms", "차 ms", "짝 수"], rows)
    high, upper = data[data["rtt_high"]], data[data["path_level"] >= 1]
    quiet = upper[~upper["rtt_high"]]
    lines += [f"높은 무리와 경로 층(6번과 같은 층, main2 기준): 높은 무리 {len(high)}회차 중 경로 층 ≥ 1이 {int((high['path_level'] >= 1).sum())}회차다. "
              f"경로 층 ≥ 1인 {len(upper)}회차 중 {len(quiet)}회차는 높은 무리가 아니다"
              + (f"(차 {quiet['ping_minus_path'].min():.2f}~{quiet['ping_minus_path'].max():.2f} ms)" if len(quiet) else "") + ". "
              "실측 왕복이 한 프레임 크면 경로도 컸지만, 경로가 한 프레임 커도 실측 왕복은 그대로인 회차가 있다.", ""]
    lines += [f"근거: S12 1부 3.1절(main)과 같은 함수 `tools/s12_env_check.py:121-149`(경로는 `tools/cmclab/envstats.py:60-78`). "
              f"회차의 실측 왕복은 `per_run.csv` `rtt_ms`와 같다(45회차 최대 차 {data['ping_vs_per_run_ms'].abs().max():.3g} ms). 회차 값은 `loss_rtt.csv`.", ""]
    return write("loss_rtt", lines, data)


# ---- 4. 부록 A 확인 ----

def block_key(item) -> tuple[str, int]:
    block = "A" if "A" in str(item.block) else str(item.block)   # A_mbase_a01(A,D)은 A로 센다
    return block, int(item.set_host_fps)


def item4(pr: pd.DataFrame) -> list[str]:
    rows = []
    for item in pr[pr["predict"] == "cmc"].itertuples():
        run = Run(RUNS / item.run_id)
        send = run.trial("host_srv_send")
        acks, drops = send[send["result"] == "ack_sent"], send[send["result"] == "ack_dropped"]
        ack_bad = int((~f32_gt(acks["since_ack_s"], acks["threshold_s"])).sum() + f32_gt(drops["since_ack_s"], drops["threshold_s"]).sum())
        frames = np.sort(acks["frame"].to_numpy())
        every = np.sort(run.table("host_srv_send").query("result == 'ack_sent'")["frame"].to_numpy())
        if len(acks):
            low = acks.loc[acks["since_ack_s"].idxmin()]
            earlier = every[every < low["frame"]]
            frames_at_min = int(low["frame"] - earlier[-1]) if len(earlier) else -1
        else:
            frames_at_min = -1
        gap_since = math.nan
        if frames.size > 1:
            gap_index = int(np.argmin(np.diff(frames)))
            gap_since = float(acks.loc[acks["frame"] == frames[gap_index + 1], "since_ack_s"].iloc[0])
        sent_moves = run.trial("client_cli_send")
        replay = run.trial("client_cli_replay")
        resp = run.trial("client_cli_resp")
        log = (run.dir / "client.log").read_text(encoding="utf-8", errors="replace")
        judge, move = run.trial("host_srv_judge"), run.trial("host_srv_move")
        keys = move[["qpc_s", "frame", "client_ts", "move_type", "result"]]
        dup = int(keys.duplicated(["frame", "client_ts"]).sum())
        dups = keys[keys.duplicated(["frame", "client_ts"], keep=False)]
        dup_new_old = int(dups.groupby(["frame", "client_ts"])["move_type"].agg(lambda s: "New" in set(s)).astype(bool).sum()) if len(dups) else 0
        # 짝: 판정 행은 ServerMove_PerformMovement 안(Super 안)에서, 이동 행은 Super 뒤에 쓴다. 행의 qpc는 AddRow 때 찍는다
        # (Source/CmcLab/CmcLabRunSubsystem.h:74). 그래서 같은 (frame, client_ts)에서 판정 행 다음에 처음 쓴 이동 행이 그 판정의 이동이다.
        left = judge[["qpc_s", "frame", "client_ts"]].assign(key=lambda f: f["frame"].astype(str) + "|" + f["client_ts"]).sort_values("qpc_s")
        right = keys.assign(key=lambda f: f["frame"].astype(str) + "|" + f["client_ts"]).sort_values("qpc_s")[["qpc_s", "key", "move_type", "result"]]
        merged = pd.merge_asof(left, right, on="qpc_s", by="key", direction="forward")
        judged_new = merged[merged["move_type"] == "New"][["frame", "client_ts"]]
        new = move[move["move_type"] == "New"].merge(judged_new.assign(judged=1), on=["frame", "client_ts"], how="left")
        unjudged = new[new["judged"].isna()]
        block, fps = block_key(item)
        rows.append({"run_id": item.run_id, "block": block, "host_fps": fps, "ack_sent": len(acks), "ack_dropped": len(drops),
                     "ack_threshold_s": float(acks["threshold_s"].iloc[0]) if len(acks) else math.nan,
                     "ack_since_min_s": float(acks["since_ack_s"].min()) if len(acks) else math.nan,
                     "ack_frames_at_min": frames_at_min,
                     "ack_frames_min": int(np.diff(frames).min()) if frames.size > 1 else -1, "ack_min_gap_since_s": gap_since, "ack_rule_bad": ack_bad,
                     "sent_pending": int((sent_moves["move_type"] == "Pending").sum()), "sent_old": int((sent_moves["move_type"] == "Old").sum()),
                     "sent_combined": int((sent_moves["merged_moves"] > 1).sum()),
                     "host_frame_max_ms": float(item.host_frame_max_ms),
                     "replay_max": int(replay["replay_count"].max()) if len(replay) else 0,
                     "replay_max_per_run_csv": item.replay_max, "saved_before_max": int(resp["saved_before"].max()) if len(resp) else 0,
                     "hit_limit_lines": log.count("Hit limit of"),
                     "judge_rows": len(judge), "judged_new": int((merged["move_type"] == "New").sum()),
                     "judged_pending": int((merged["move_type"] == "Pending").sum()), "judged_old": int((merged["move_type"] == "Old").sum()),
                     "judged_unmatched": int(merged["move_type"].isna().sum()), "move_key_duplicates": dup, "dup_keys_with_new": dup_new_old,
                     "recv_new": int((move["move_type"] == "New").sum()), "recv_pending": int((move["move_type"] == "Pending").sum()),
                     "recv_old": int((move["move_type"] == "Old").sum()),
                     "pending_processed": int(((move["move_type"] == "Pending") & (move["result"] == "processed")).sum()),
                     "old_processed": int(((move["move_type"] == "Old") & (move["result"] == "processed")).sum()),
                     "new_unjudged": len(unjudged), "new_unjudged_rejected": int((unjudged["result"] == "rejected").sum())})
    data = pd.DataFrame(rows)
    order = [("A", 60), ("B", 60), ("C", 60), ("D", 60), ("D", 45), ("D", 30), ("E", 60)]
    table = []
    short = []
    for block, fps in order:
        g = data[(data["block"] == block) & (data["host_fps"] == fps)]
        replay = int(g["replay_max"].max())
        best = g.loc[g["ack_since_min_s"].idxmin()]
        fewest = g.loc[g["ack_frames_min"].idxmin()]
        if fewest["ack_frames_min"] < best["ack_frames_at_min"]:
            short.append(f"{block}·{fps} fps `{fewest['run_id']}` {int(fewest['ack_frames_min'])}프레임(경과 {fewest['ack_min_gap_since_s']:.4f} s, "
                         f"그 회차 호스트 최대 프레임 {fewest['host_frame_max_ms']:.1f} ms)")
        table.append([block if block != "E" else "E(CMC)", fps, len(g), int(g["ack_sent"].sum()),
                      f"{best['ack_since_min_s']:.9g} ({int(best['ack_frames_at_min'])})", int(g["ack_rule_bad"].sum()),
                      f"{replay} / 96" if replay else "재실행 없음", int(g["saved_before_max"].max()),
                      int(g["judge_rows"].sum()), f"{int(g['judged_pending'].sum())} / {int(g['judged_old'].sum())}",
                      f"{int(g['recv_pending'].sum())} / {int(g['recv_old'].sum())}"])
    lines = ["# S14-4 부록 A 확인(ack 간격, 재실행 이동 수, 판정 대상 이동)", "",
             "정의: main2 CMC 165회차(A~D 140, E의 CMC 25) 시행 구간. ack 간격 = 호스트가 ack를 보낸 호출에서 직전 ack 전송 뒤 월드 시각 차(엔진과 같은 float 식 `since_ack_s`)의 최소, "
             "괄호는 이웃한 ack 전송 사이 호스트 프레임 수의 최소. 재실행 이동 수 = 보정을 받은 프레임에 클라이언트가 다시 돌린 저장 이동 수(재실행 직전 `SavedMoves.Num()`). "
             "응답 직전 저장 이동 = ack·보정을 받기 직전 저장 이동 수. 판정 행의 이동 종류 = 판정 행마다 같은 프레임·타임스탬프로 받은 이동의 종류(`srv_move.move_type`).", ""]
    lines += md_table(["블록", "호스트 fps", "회차", "ack 보냄", "ack 간격 최소 s (프레임)", "ack 규칙 어긋남", "재실행 이동 수 최대 / 한도",
                       "응답 직전 저장 이동 최대", "판정 행", "Pending / Old 판정", "받은 Pending / Old"], table)
    lines += [f"함께 본 것: ack 간격의 괄호는 최소 경과였던 간격의 호스트 프레임 수다. 이웃 ack 사이 프레임 수가 그보다 적은 간격은 "
              + ("; ".join(short) if short else "없다") + "이고, 경과는 0.1 s를 넘었다. "
              f"클라이언트 로그의 `Hit limit of`(96개에 닿아 모두 버림) {int(data['hit_limit_lines'].sum())}줄. "
              f"판정 행은 같은 프레임·타임스탬프에서 그 판정 뒤 처음 쓴 이동 행에 붙였다(판정 행은 이동 처리 안에서, 이동 행은 처리 뒤에 쓴다). 짝이 없는 판정 행 {int(data['judged_unmatched'].sum())}. "
              f"한 프레임에 같은 타임스탬프의 이동 행이 둘 이상인 경우(덧붙은 {int(data['move_key_duplicates'].sum())}행)는 대부분 같은 Old 이동이 한 프레임에 두 RPC 이상으로 다시 온 것이고, "
              f"New와 겹친 키는 {int(data['dup_keys_with_new'].sum())}개다. "
              f"판정 행이 없는 NewMove {int(data['new_unjudged'].sum())}개. "
              f"받은 Old {int(data['recv_old'].sum())}개 중 처리된 것 {int(data['old_processed'].sum())}개, 나머지는 시각 검사에서 거부되어 종류 확인 전에 돌아갔다(`CharacterMovementComponent.cpp:9749-9762`). "
              f"클라이언트가 보낸 Pending {int(data['sent_pending'].sum())}개, 결합 이동 {int(data['sent_combined'].sum())}개라 Pending 판정 0건은 받은 Pending이 없어서다. "
              f"재실행 이동 수 최대는 `per_run.csv` `replay_max`와 같다(어긋남 {int((data['replay_max'] != data['replay_max_per_run_csv'].fillna(0)).sum())}회차).", "",
              "Pending이 없던 까닭: [확인] 클라이언트는 직전 송신 뒤 경과가 `ClientNetSendMoveDeltaTime`(0.0166 s, `Engine/Config/BaseGame.ini:33`)보다 짧을 때만 이동을 미뤄 Pending으로 둔다"
              "(`CharacterMovementComponent.cpp:8793-8806`, `12640-12648`). 연결 속도(`run_info.net_speed` 100000)가 `ClientNetSendMoveThrottleAtNetSpeed`(10000, `BaseGame.ini:36`)보다 커서 "
              "이 값이 그대로 쓰인다. [추론] 클라이언트 60 fps의 송신 간격은 약 16.67 ms라 미루지 않았다.", "",
              "근거: [확인] ack 최소 간격 0.1 s(`CharacterMovementComponent.cpp:691`), 비교는 float 경과 > 0.1(`:10792`), ack와 보정은 기준 시각을 따로 둔다(`:10794`, `:10816`). "
              "저장 이동 한도 96(`:12017`), 닿으면 모두 버린다(`:12097-12106`). 엔진은 NewMove일 때만 판정 함수를 부른다(`:9815-9819`). "
              "[확인: 우리 코드] 판정 행은 `ServerMoveHandleClientError`가 불릴 때마다 이동 종류를 가리지 않고 쓴다(`Source/CmcLab/CmcLabCharacterMovementComponent.cpp:117-143`). "
              "회차별 값은 `appendix_a.csv`.", ""]
    return write("appendix_a", lines, data)


# ---- 5. B_rtt400_r4 큰 보정 22건 ----

def qpc_start(run: Run) -> float:
    event = run.table("host_event")
    return float(event.loc[event["event"] == "trial_start_send", "qpc_s"].iloc[0])


def b400_run(run: Run) -> dict:
    """한 회차의 표들을 시행 시작(qpc) 기준 초로 맞춘다."""
    start = qpc_start(run)
    inject = run.table("host_srv_inject").sort_values("qpc_s")
    send = run.table("host_srv_send")
    judge = run.table("host_srv_judge")
    corr = send[send["result"].isin(["corr_sent", "corr_dropped"])].copy()
    corr["t"] = corr["qpc_s"] - start
    judge = judge.copy()
    judge["t"] = judge["qpc_s"] - start
    replay = run.table("client_cli_replay")
    table = h2.replay_table(run)
    lost = lost_moves(run, table).assign(t=table["qpc_s"].to_numpy(float) - start, screen_cm=table["screen_cm"].to_numpy(float),
                                         target_ts=table["target_ts"].to_numpy(), replay_count=table["replay_count"].to_numpy())
    adjust = run.table("client_cli_adjust")
    resp = run.table("client_cli_resp")
    return {"start": start, "inject": inject.assign(t=inject["qpc_s"] - start), "corr": corr, "judge": judge, "replay": replay,
            "lost": lost, "adjust": adjust.assign(t=adjust["qpc_s"] - start), "resp": resp.assign(t=resp["qpc_s"] - start)}


def item5(pr: pd.DataFrame) -> list[str]:
    runs = pr[pr["condition_id"] == "B_rtt400"]["run_id"].tolist()
    pulses, events = [], []
    for run_id in runs:
        data = b400_run(Run(RUNS / run_id))
        on = data["inject"][data["inject"]["action"] == "on"]
        off = data["inject"][data["inject"]["action"] == "off"]
        for index, row in enumerate(on.itertuples()):
            begin = row.t
            end = float(off[off["pulse_index"] == row.pulse_index]["t"].iloc[0])
            stop = float(on["t"].iloc[index + 1]) if index + 1 < len(on) else math.inf
            corr = data["corr"][(data["corr"]["t"] >= begin) & (data["corr"]["t"] < stop)]
            decided = data["judge"][(data["judge"]["t"] >= begin) & (data["judge"]["t"] < stop) & (data["judge"]["result"] == "correction_decided")]
            lost = data["lost"][(data["lost"]["t"] >= begin) & (data["lost"]["t"] < stop)]
            before = data["corr"][(data["corr"]["t"] < begin) & (data["corr"]["result"] == "corr_sent")]
            pulses.append({"run_id": run_id, "pulse": int(row.pulse_index), "on_s": begin, "off_s": end,
                           "since_last_sent_s": begin - float(before["t"].iloc[-1]) if len(before) else math.nan,
                           "decided": len(decided), "sent": int((corr["result"] == "corr_sent").sum()),
                           "dropped": int((corr["result"] == "corr_dropped").sum()),
                           "first_decided_after_on_s": float(decided["t"].min()) - begin if len(decided) else math.nan,
                           "err_x_min_cm": float(decided["loc_diff_x"].min()) if len(decided) else math.nan,
                           "err_x_max_cm": float(decided["loc_diff_x"].max()) if len(decided) else math.nan,
                           "large": int((corr["large_correction"] == 1).sum()),
                           "lost1": int((lost["lost"] == 1).sum()), "lost2": int((lost["lost"] == 2).sum()),
                           "lost_t": ";".join(f"{t:.3f}" for t in lost.loc[lost["lost"] > 0, "t"])})
        if run_id.endswith("_r4"):
            r4 = data
    pulses = pd.DataFrame(pulses)
    # r4: 큰 보정 22건과 그 앞 사건
    corr, judge = r4["corr"], r4["judge"].drop_duplicates("client_ts").set_index("client_ts")
    large = corr[corr["large_correction"] == 1].sort_values("t")
    sent_all = corr[corr["result"] == "corr_sent"].sort_values("t")
    adjust = r4["adjust"][r4["adjust"]["found"] == 1].drop_duplicates("target_ts").set_index("target_ts")
    replay_by_target = r4["lost"].drop_duplicates("target_ts").set_index("target_ts")
    rows = []
    for number, row in enumerate(large.itertuples(), 1):
        previous = sent_all[sent_all["frame"] < row.frame]
        j = judge.loc[row.pending_ts]
        received = adjust.loc[row.pending_ts] if row.result == "corr_sent" and row.pending_ts in adjust.index else None
        replay = replay_by_target.loc[row.pending_ts] if received is not None and row.pending_ts in replay_by_target.index else None
        rows.append({"n": number, "decided_s": float(j["t"]), "err_x_cm": float(j["loc_diff_x"]), "err_cm": float(j["loc_diff_cm"]),
                     "result": row.result, "send_s": row.t, "since_adj_s": f"{row.since_adj_s:.9g}",
                     "k": int(row.frame - previous["frame"].iloc[-1]) if len(previous) else -1,
                     "client_recv_s": float(received["t"]) if received is not None else math.nan,
                     "replay_count": int(replay["replay_count"]) if replay is not None else -1,
                     "screen_cm": float(replay["screen_cm"]) if replay is not None else math.nan})
    large_rows = pd.DataFrame(rows)
    first_large = float(large_rows["decided_s"].min())
    lost_before = r4["lost"][(r4["lost"]["lost"] > 0) & (r4["lost"]["t"] < first_large)].sort_values("t")
    event = lost_before.iloc[-1]
    resp = r4["resp"][r4["resp"]["frame"] == event["frame"]].sort_values("qpc_s")
    p4 = pulses[(pulses["run_id"].str.endswith("_r4")) & (pulses["pulse"] == 4)].iloc[0]
    last_before = sent_all[sent_all["t"] < first_large].iloc[-1]
    send_all = Run(RUNS / [r for r in runs if r.endswith("_r4")][0]).table("host_srv_send")
    send_all = send_all.assign(t=send_all["qpc_s"] - r4["start"])
    sent_time = {r.target_ts: float(send_all.loc[(send_all["pending_ts"] == r.target_ts) & send_all["result"].isin(["ack_sent", "corr_sent"]), "t"].iloc[0])
                 for r in resp.itertuples() if ((send_all["pending_ts"] == r.target_ts) & send_all["result"].isin(["ack_sent", "corr_sent"])).any()}
    head = [["펄스 4 시작 / 끝", f"{p4.on_s:.3f} / {p4.off_s:.3f}", "서버 `MaxWalkSpeed` 500 → 475 → 500 cm/s(`srv_inject`)"],
            ["첫 큰 보정 앞 마지막 보정 전송", f"{last_before['t']:.3f}", f"대상 `{last_before['pending_ts']}`, 판정 오차 x {float(judge.loc[last_before['pending_ts'], 'loc_diff_x']):+.2f} cm"],
            ["클라이언트: 보정 뒤 같은 프레임 ack", f"{event['t']:.3f}",
             " → ".join(f"{r.kind} `{r.target_ts}`(저장 {int(r.saved_before)}→{int(r.saved_after)}, 호스트가 보낸 시각 {sent_time.get(r.target_ts, math.nan):.3f})"
                        for r in resp.itertuples())
             + f", 지워진 이동 {int(event['lost'])}개, 재실행 {int(event['replay_count'])}개, 화면상 보정 거리 {event['screen_cm']:.2f} cm"],
            ["첫 큰 보정 결정 / 마지막 큰 보정 결정", f"{first_large:.3f} / {large_rows['decided_s'].max():.3f}",
             f"22건, 판정 오차 x {large_rows['err_x_cm'].min():+.2f}~{large_rows['err_x_cm'].max():+.2f} cm(서버 − 클라이언트, +면 서버가 앞)"]]
    lines = ["# S14-5 B_rtt400_r4 큰 보정 22건(선택)", "",
             "정의: main2 `B_rtt400` 5회차(설정 왕복 400 ms, 순간형 −25 cm/s 0.5 s × 4, 기본 속도 500 cm/s). 시각은 호스트 `trial_start_send`의 qpc를 0으로 한 초(두 프로세스 공통 시계). "
             "판정 오차 x = 그 이동의 서버 위치 − 클라이언트 보고 위치의 이동 방향(+x) 성분. 펄스로 쌓이는 오차는 서버가 느려 음수다(크기는 펄스 동안 서버가 느린 속도로 처리한 이동 수 × 25/60 cm, 30개면 12.5 cm). "
             "지워진 이동 = 보정을 받은 같은 프레임에서 그 뒤 ack가 지워 재실행되지 않은 저장 이동 수(1번 `size.md` 참고).", "",
             "## r4 사건 순서", ""]
    lines += md_table(["사건", "시각 s", "내용"], head)
    lines += ["## r4 큰 보정 22건", ""]
    lines += md_table(["#", "결정 s", "판정 오차 x cm", "결과", "보낸·버린 시각 s", "`since_adj_s`", "k", "클라이언트 수신 s", "재실행 수", "화면상 보정 거리 cm"],
                      [[r.n, f"{r.decided_s:.3f}", f"{r.err_x_cm:+.2f}", "보냄" if r.result == "corr_sent" else "버림", f"{r.send_s:.3f}", f"`{r.since_adj_s}`", r.k,
                        "" if math.isnan(r.client_recv_s) else f"{r.client_recv_s:.3f}", "" if r.replay_count < 0 else r.replay_count,
                        "" if math.isnan(r.screen_cm) else f"{r.screen_cm:.2f}"] for r in large_rows.itertuples()])
    lines += ["## 같은 조건 5회차 × 펄스 4개", "",
              "묶음 = 펄스 시작부터 다음 펄스 시작(마지막은 시행 끝)까지. 판정 오차 x는 그 묶음의 보정 결정들의 최소·최대.", ""]
    lines += md_table(["회차", "펄스", "시작 s", "직전 보정 전송 뒤 s", "결정 / 보냄 / 버림", "첫 결정까지 s", "판정 오차 x 최소 ~ 최대 cm", "지워진 이동 1개 / 2개", "큰 보정"],
                      [[f"`{r.run_id.removeprefix('main2_')}`", r.pulse, f"{r.on_s:.3f}", "-" if math.isnan(r.since_last_sent_s) else f"{r.since_last_sent_s:.3f}",
                        f"{r.decided} / {r.sent} / {r.dropped}", f"{r.first_decided_after_on_s:.3f}", f"{r.err_x_min_cm:+.2f} ~ {r.err_x_max_cm:+.2f}",
                        f"{r.lost1} / {r.lost2}", r.large] for r in pulses.itertuples()])
    lost_any = pulses[(pulses["lost1"] + pulses["lost2"]) > 0]
    other = pulses[(pulses["lost1"] + pulses["lost2"]) == 0]
    first_recv = large_rows[large_rows["result"] == "corr_sent"]["client_recv_s"].min()
    lines += [f"B_rtt400 20개 펄스에서 지워진 이동 사건이 있던 펄스: " + ", ".join(f"`{r.run_id.removeprefix('main2_')}` 펄스 {r.pulse}(1개 {r.lost1}번, 2개 {r.lost2}번, 큰 보정 {r.large})"
                                                         for r in lost_any.itertuples()) + ".", "",
              f"[확인: 측정] r4의 큰 보정 22건은 판정 오차 x가 {large_rows['err_x_cm'].min():+.2f}~{large_rows['err_x_cm'].max():+.2f} cm로 서버가 앞이고, 22건 동안 커지지 않았다. "
              f"지워진 이동이 없던 펄스 {len(other)}개의 보정 결정은 x가 {other['err_x_min_cm'].min():+.2f}~{other['err_x_max_cm'].max():+.2f} cm로 모두 음수(서버가 뒤)다. "
              f"그래서 16.67 cm는 펄스로 쌓인 오차가 아니라 이동 두 개 거리(2 × 500/60 = 16.67 cm)의 어긋남이다. "
              f"그 앞 {event['t']:.3f} s에 클라이언트가 보정을 받은 같은 프레임에서 두 이동 뒤 이동의 ack를 처리해, 저장 이동 2개가 재실행되지 않았다(위 사건 표). "
              f"첫 큰 보정 결정은 그 {first_large - event['t']:.3f} s 뒤, 마지막 큰 보정 결정은 첫 큰 보정이 클라이언트에 닿은 {first_recv:.3f} s의 {large_rows['decided_s'].max() - first_recv:.3f} s 뒤다. "
              "[추론] 그 프레임 뒤 클라이언트는 두 이동만큼 뒤에 놓였고, 서버는 그 뒤 이동들을 16.67 cm(15 cm 초과) 오차로 판정했다. "
              "첫 큰 보정이 닿아 위치가 돌아온 뒤에 보낸 이동이 서버에 닿기 전까지 큰 보정이 이어졌다(편도 약 0.2 s). 근거 줄은 `size.md`의 [확인]과 같다.", ""]
    pulses.to_csv(OUT / "b400_pulses.csv", index=False, encoding="utf-8")
    return write("b400_r4", lines, large_rows)


# ---- 6. 경로 시간의 층과 위상 ----

def pair_times(run_dir: Path) -> pd.DataFrame | None:
    """envstats.paths(tools/cmclab/envstats.py:60-78)와 같은 짝짓기로 짝마다 상행·하행과 송신 프레임을 돌려준다."""
    send, move = envstats._table(run_dir, "client_cli_send"), envstats._table(run_dir, "host_srv_move")
    reply, resp = envstats._table(run_dir, "host_srv_send"), envstats._table(run_dir, "client_cli_resp")
    if any(item is None or item.empty for item in (send, move, reply, resp)):
        return None
    trial = set(envstats.trial_frames(run_dir, "host")["frame"])
    sent = send.drop_duplicates("ts").set_index("ts")["qpc_s"]
    got = move[(move["move_type"] == "New") & move["frame"].isin(trial)].drop_duplicates("client_ts").set_index("client_ts")["qpc_s"]
    out = reply[reply["result"].isin(["ack_sent", "corr_sent"]) & reply["frame"].isin(trial)].drop_duplicates("pending_ts").set_index("pending_ts")["qpc_s"]
    back = resp.drop_duplicates("target_ts").set_index("target_ts")["qpc_s"]
    stamps = got.index.intersection(sent.index).intersection(out.index).intersection(back.index)
    return pd.DataFrame({"up_ms": (got[stamps] - sent[stamps]).to_numpy() * 1e3, "down_ms": (back[stamps] - out[stamps]).to_numpy() * 1e3,
                         "send_qpc": sent[stamps].to_numpy()})


def fold_period_ms(host_fps: float, client_fps: float) -> float:
    """두 프레임 주기의 최대공약수(ms). 60/60·30/60 = 16.667, 45/60 = 5.556."""
    return 1000 / float(np.lcm(int(round(host_fps)), int(round(client_fps))))


def phase_stats(run_dir: Path, host_fps: float, client_fps: float) -> dict:
    """클라이언트 frame 행 qpc − 직전 호스트 frame 행 qpc를 G로 접은 원형 평균(analysis/common.py:37-47과 같은 자리), 1초 창별 이동."""
    host_frames, client_frames = envstats.trial_frames(run_dir, "host"), envstats.trial_frames(run_dir, "client")
    host, client = host_frames["qpc_s"].to_numpy(), client_frames["qpc_s"].to_numpy()
    period = fold_period_ms(host_fps, client_fps)
    # 프레임 시작 간격(엔진 DeltaTime, UnrealEngine.cpp:2795)이 1/fps를 넘은 양의 합. 클라이언트가 늦어지면 φ가 커지고 호스트가 늦어지면 작아진다
    host_excess = float(((host_frames["delta_s"].iloc[1:] - 1 / host_fps) * 1e3).sum())
    client_excess = float(((client_frames["delta_s"].iloc[1:] - 1 / client_fps) * 1e3).sum())
    index = np.searchsorted(host, client) - 1
    keep = index >= 0
    delta = (client[keep] - host[index[keep]]) * 1e3
    turn = np.exp(2j * np.pi * (delta % period) / period)
    angle = lambda part: float(np.angle(part.mean()) % (2 * np.pi) / (2 * np.pi) * period)  # noqa: E731
    second = np.floor(client[keep] - client[keep][0]).astype(int)
    windows = np.array([np.angle(turn[second == s].mean()) for s in np.unique(second) if (second == s).sum() >= 10])
    unwrapped = np.unwrap(windows) / (2 * np.pi) * period
    drift = float(unwrapped[-1] - unwrapped[0])
    expected = client_excess - host_excess
    return {"fold_ms": period, "phase_ms": angle(turn), "phase_conc": float(abs(turn.mean())),
            "phase_range_ms": float(unwrapped.max() - unwrapped.min()), "phase_drift_ms": drift,
            "phase_windows": len(windows), "host_excess_ms": host_excess, "client_excess_ms": client_excess,
            "drift_expected_ms": expected, "drift_residual_ms": float((drift - expected + period / 2) % period - period / 2)}


def item6(pr: pd.DataFrame) -> list[str]:
    o1 = pd.read_csv(MAIN2 / "cause_h4_obs_paths.csv")
    o1 = o1[o1["set"] == "main2"].set_index("run_id")
    rows = []
    for item in pr[pr["predict"] == "cmc"].itertuples():
        run_dir = RUNS / item.run_id
        stats = json.loads((run_dir / "env_stats.json").read_text(encoding="utf-8"))
        pairs = pair_times(run_dir)
        phase = phase_stats(run_dir, item.set_host_fps, item.set_client_fps)
        rows.append({"run_id": item.run_id, "condition_id": item.condition_id, "set_rtt_ms": int(item.set_rtt_ms), "host_fps": int(item.set_host_fps),
                     "loss": int(item.set_loss_pct), **phase, "per_run_phase_ms": item.phase_ms,
                     "path_ms": stats["paths"]["path_ms"]["median"], "up_ms": stats["paths"]["up_ms"]["median"], "down_ms": stats["paths"]["down_ms"]["median"],
                     "path_recomputed_ms": float(np.median(pairs["up_ms"] + pairs["down_ms"])), "pairs": len(pairs),
                     "pairs_up": pairs["up_ms"].to_numpy(), "pairs_down": pairs["down_ms"].to_numpy(),
                     "rtt_ms": item.rtt_ms, "rtt_high": bool(item.rtt_high), "trip_excess_ms": item.trip_excess_ms,
                     "o1_level": int(o1.loc[item.run_id, "level"]), "host_slow": int(item.host_over_25ms), "client_slow": int(item.client_over_25ms)})
    data = pd.DataFrame(rows)
    key = ["set_rtt_ms", "host_fps", "loss"]
    data["base_ms"] = data.groupby(key)["path_ms"].transform("min")
    data["level"] = ((data["path_ms"] - data["base_ms"]) / FRAME_MS).round().astype(int)
    # 상행·하행에서 위상 몫을 뺀 값(60/60만): 받는 쪽이 다음 프레임 시작을 기다리는 시간은 상행 −φ, 하행 +φ로 변한다[추론]
    same = data["host_fps"] == 60
    data["u_up_ms"] = np.where(same, data["up_ms"] + data["phase_ms"], np.nan)
    data["u_down_ms"] = np.where(same, data["down_ms"] - data["phase_ms"], np.nan)
    for name in ("u_up", "u_down"):
        low = data.groupby(key)[f"{name}_ms"].transform("min")
        data[f"{name}_level"] = ((data[f"{name}_ms"] - low) / FRAME_MS).round()
    hi_up, hi_down = [], []
    for r in data.itertuples():
        up = r.pairs_up + (r.phase_ms if r.host_fps == 60 else 0)
        down = r.pairs_down - (r.phase_ms if r.host_fps == 60 else 0)
        hi_up.append(float((up - np.percentile(up, 1) > FRAME_MS / 2).mean()))
        hi_down.append(float((down - np.percentile(down, 1) > FRAME_MS / 2).mean()))
    data["up_hi_share"], data["down_hi_share"] = hi_up, hi_down
    data = data.drop(columns=["pairs_up", "pairs_down"])
    data["phase_vs_per_run_ms"] = np.where(same, np.abs(((data["phase_ms"] - data["per_run_phase_ms"]) + 8.3333) % FRAME_MS - 8.3333), np.nan)
    # 변경 2: O1(main·main2 최솟값)과 층이 다른 회차, 보고서 숫자
    diff = data[data["level"] != data["o1_level"]]
    d45 = data[data["condition_id"] == "D_h45_rtt100"]
    lines = ["# S14-6 경로 시간의 층과 위상(선택)", "",
             "정의: main2 CMC 165회차 시행 구간. 위상 φ = 클라이언트 frame 행 qpc − 직전 호스트 frame 행 qpc를 두 프레임 주기의 최대공약수 G(60/60·30/60 fps 16.667 ms, 45/60 fps 5.556 ms)로 접은 원형 평균"
             "(frame 행은 넷 수신 처리 뒤 `OnWorldPreActorTick`에서 쓴다). 회차 안 이동 = 1초 창마다 접은 원형 평균을 이어 붙인(unwrap) 값의 범위. "
             "경로·상행·하행 = `env_stats.json`의 짝 중앙값. 층 ℓ = round((경로 − 기준)/16.667 ms), 기준 = main2의 같은 설정(설정 왕복·호스트 fps·손실) 최솟값. "
             "ũ_up = 상행 + φ, ũ_down = 하행 − φ(60/60만), ℓ_up·ℓ_down = 같은 설정 최솟값 기준 16.667 ms 단위.", "",
             "## 층 기준을 main2만으로 잡았을 때(변경 2)", ""]
    lines += [f"- O1 정의(main·main2 최솟값)와 층이 다른 main2 회차: {len(diff)}개" + (" — " + ", ".join(f"`{r.run_id}` {r.o1_level}→{r.level}" for r in diff.itertuples()) if len(diff) else "") + ".",
              f"- 6.1절 \"층 1 이상 165회차 중 71회차(43.0%)\": main2 기준으로 {int((data['level'] >= 1).sum())}회차({(data['level'] >= 1).mean() * 100:.1f}%). "
              f"층 값은 {sorted(data['level'].unique().tolist())}(= 최솟값 + " + ", ".join(f"{level * FRAME_MS:.1f}" for level in sorted(data['level'].unique())) + " ms).",
              f"- 6.5절 D_h45_rtt100: " + ", ".join(f"층 {level} {len(g)}회차 trip − RTT 평균 {g['trip_excess_ms'].mean():.2f} ms" for level, g in d45.groupby("level")) + ".",
              f"- 실측 왕복 높은 무리(호스트 60 fps): `per_run.csv` `rtt_high` {int(pr.loc[pr['set_host_fps'] == 60, 'rtt_high'].sum())}/{int((pr['set_host_fps'] == 60).sum())}. "
              "[확인] 기준은 `analysis/tables.py:83-87`의 같은 분석 묶음 안 (설정 왕복, 호스트 fps) 최솟값이고, 판정 분석은 `analyze.py \"main2_*\"`로 main2 회차만 넣었다. "
              f"다시 계산: {recheck_rtt_high(pr)}.", ""]
    # 설정별 표
    rows = []
    for (rtt, fps, loss), g in data.groupby(key):
        counts = lambda column: ", ".join(f"ℓ{int(k)} {v}" for k, v in g[column].value_counts().sort_index().items())  # noqa: E731
        upper = g[g["level"] >= 1]
        split = ""
        if fps == 60 and len(upper):
            split = f"{int((upper['u_up_level'] >= 1).sum())} / {int((upper['u_down_level'] >= 1).sum())} / {len(upper)}"
        rows.append([rtt, fps, loss, len(g), counts("level"), counts("o1_level"), f"{g['phase_ms'].min():.2f}~{g['phase_ms'].max():.2f}",
                     f"{g['phase_range_ms'].median():.3f} ({g['phase_range_ms'].max():.3f})", split,
                     f"{g['up_hi_share'].mean():.2f} / {g['down_hi_share'].mean():.2f}"])
    lines += ["## 설정별", "",
              "ℓ≥1 회차의 ũ 층 = ℓ ≥ 1인 회차 중 ũ_up 층 ≥ 1 / ũ_down 층 ≥ 1 / 그 회차 수(60/60만). 위쪽 무리 비율 = 회차 안 짝들 중 ũ가 그 회차 1% 값보다 8.3 ms 넘게 큰 비율(회차 평균, 상행 / 하행).", ""]
    lines += md_table(["설정 왕복 ms", "호스트 fps", "손실 %", "회차", "층(main2 기준)", "층(O1)", "위상 φ ms", "회차 안 위상 이동 중앙(최대) ms",
                       "ℓ≥1 회차의 ũ 층 상행 / 하행 / 회차", "위쪽 무리 비율 상행 / 하행"], rows)
    # 60/60 위상 구간 × 층
    sixty = data[same].copy()
    sixty["bin"] = (sixty["phase_ms"] // (FRAME_MS / 8)).astype(int)
    rows = []
    for b, g in sixty.groupby("bin"):
        rows.append([f"{b * FRAME_MS / 8:.2f}~{(b + 1) * FRAME_MS / 8:.2f}", len(g), ", ".join(f"ℓ{int(k)} {v}" for k, v in g["level"].value_counts().sort_index().items()),
                     ", ".join(f"{int(k)}: {v}" for k, v in g["u_up_level"].value_counts().sort_index().items()),
                     ", ".join(f"{int(k)}: {v}" for k, v in g["u_down_level"].value_counts().sort_index().items()),
                     f"{g['up_hi_share'].mean():.2f} / {g['down_hi_share'].mean():.2f}"])
    lines += ["## 60/60 fps 회차: 위상 구간별 층", "", f"호스트·클라이언트 60 fps {len(sixty)}회차(설정이 섞임, 층은 설정 안에서 잰 값).", ""]
    lines += md_table(["위상 φ ms", "회차", "층", "ũ_up 층(값: 회차)", "ũ_down 층(값: 회차)", "위쪽 무리 비율 상행 / 하행"], rows)
    # D 45 fps 경계 프레임과 위상(main2, 참고로 dfixed)
    fixed = pd.read_csv(MAIN2 / "fixed_cmp" / "per_run.csv")
    fixed = fixed[fixed["kind"] == "measure"]
    d_rows = []
    for name, frame in (("main2", pr), ("dfixed", fixed)):
        part = frame[(frame["set_host_fps"] == 45)]
        for item in part.itertuples():
            one = part[part["run_id"] == item.run_id].assign(block="D")
            summary, _ = s12_env_check.boundary(one, RUNS)
            s = summary.iloc[0]
            phase = phase_stats(RUNS / item.run_id, 45, 60)
            stats = json.loads((RUNS / item.run_id / "env_stats.json").read_text(encoding="utf-8"))
            base = data[(data["set_rtt_ms"] == item.set_rtt_ms) & (data["host_fps"] == 45) & (data["loss"] == 0)]["base_ms"].iloc[0]
            d_rows.append({"set": name, "run_id": item.run_id, "set_rtt_ms": int(item.set_rtt_ms), **phase,
                           "path_ms": stats["paths"]["path_ms"]["median"], "level_main2_base": int(round((stats["paths"]["path_ms"]["median"] - base) / FRAME_MS)),
                           "gaps": int(s["gaps"]), "A_share": s["A"] / s["gaps"], "B_share": s["B"] / s["gaps"], "C_share": s["C"] / s["gaps"],
                           "trip_excess_ms": item.trip_excess_ms, "rtt_ms": item.rtt_ms})
    d45 = pd.DataFrame(d_rows)
    d45 = d45.assign(order=(d45["set"] != "main2").astype(int)).sort_values(["order", "set_rtt_ms", "phase_ms"]).drop(columns="order")
    lines += ["## D 45 fps: 경계 프레임에 보정 대기 이동이 없던 비율(C)과 위상", "",
              "C = 보낸 보정 뒤 5프레임째(0.1초가 처음 지난 프레임)에 보정 대기 이동이 오지 않은 비율(O3와 같은 함수 `s12_env_check.boundary`를 회차 하나씩). "
              "φ는 5.556 ms로 접은 값. dfixed는 호스트 고정 프레임(판정 아님, 층은 main2 기준값으로 잰 참고 값).", ""]
    lines += md_table(["세트", "회차", "설정 왕복", "φ ms", "회차 안 이동 ms", "층", "C 비율", "A / B 비율", "trip − RTT ms", "실측 왕복 ms"],
                      [[r.set, f"`{r.run_id}`", r.set_rtt_ms, f"{r.phase_ms:.2f}", f"{r.phase_range_ms:.3f}", r.level_main2_base, f"{r.C_share:.3f}",
                        f"{r.A_share:.3f} / {r.B_share:.3f}", f"{r.trip_excess_ms:.2f}", f"{r.rtt_ms:.1f}"] for r in d45.itertuples()])
    check = data.loc[same, "phase_vs_per_run_ms"]
    residual = data["drift_residual_ms"].abs()
    label = lambda b: f"{b * FRAME_MS / 8:.2f}~{(b + 1) * FRAME_MS / 8:.2f} ms"  # noqa: E731
    down_bins = ", ".join(label(b) for b, g in sixty.groupby("bin") if (g["u_down_level"] >= 1).any()) or "없음"
    up_bins = f"{sum(1 for _, g in sixty.groupby('bin') if (g['u_up_level'] >= 1).any())}개"
    main_upper = data[(data["set_rtt_ms"] == 100) & (data["host_fps"] == 60) & (data["loss"] == 0) & (data["level"] >= 1)]
    parts = []
    for name, g in d45[d45["set_rtt_ms"] == 100].groupby("set"):
        zero = g[g["level_main2_base"] == 0]
        for r in zero.itertuples():
            lowest = r.C_share == g["C_share"].min() and r.trip_excess_ms == g["trip_excess_ms"].min()
            parts.append(f"{name} 층 0 회차 `{r.run_id}`는 C {r.C_share:.3f}, trip − RTT {r.trip_excess_ms:.2f} ms로 "
                         + ("그 세트의 5회차 중 둘 다 가장 작다" if lowest else "그 세트에서 가장 작지는 않다"))
    d45_text = "; ".join(parts) + "." if parts else "층 0 회차가 없다."
    near = sixty[(sixty["phase_ms"] < FRAME_MS / 8) | (sixty["phase_ms"] >= FRAME_MS * 7 / 8)]
    middle = sixty[(sixty["phase_ms"] >= FRAME_MS * 2 / 8) & (sixty["phase_ms"] < FRAME_MS * 4 / 8)]
    lines += ["## 읽은 것", "",
              f"- 회차 안 위상 이동(60초, 1초 창): 중앙값 {data['phase_range_ms'].median():.2f} ms(사분위 {data['phase_range_ms'].quantile(.25):.2f}~{data['phase_range_ms'].quantile(.75):.2f}), "
              f"최대 {data['phase_range_ms'].max():.2f} ms. [확인: 측정] 처음→끝 이동은 두 프로세스의 프레임 시작 간격이 1/fps를 넘은 양의 합의 차(클라이언트 − 호스트)를 G로 접은 값과 "
              f"{int((residual < 0.3).sum())}/{len(data)}회차에서 0.3 ms 안, {int((residual < 0.6).sum())}회차에서 0.6 ms 안으로 같다. "
              "1 µs 아래 넘침(수십 ns)만 더하면 60초에 0.2 ms 아래라, 이동은 대부분 가끔 더 길었던 프레임에서 온다. 그래서 회차 위상 φ는 시행 평균이고, 이동이 큰 회차에서는 대략의 값이다.",
              f"- 60/60 회차의 층과 위상: φ가 0 근처(0~2.08, 14.58~16.67 ms)인 {len(near)}회차 중 층 ≥ 1이 {int((near['level'] >= 1).sum())}회차, "
              f"φ 4.17~8.33 ms인 {len(middle)}회차 중 {int((middle['level'] >= 1).sum())}회차다(설정이 섞임, 판정 아님).",
              f"- 위상 몫을 뺀 상행·하행(ũ): 하행 층 ≥ 1이 있는 위상 구간 {down_bins}, 상행 층 ≥ 1이 있는 위상 구간 {up_bins}(8구간 중, 위 표). "
              "[추론] 하행 층은 클라이언트가 다음 프레임 시작을 기다리는 시간이 φ에 따라 한 주기 접히는 데서 오고, 상행 층은 위상으로 정해지지 않는다. "
              f"설정 왕복 100 ms·60 fps·손실 0에서 층 ≥ 1인 {len(main_upper)}회차 중 ũ_up 층 ≥ 1이 {int((main_upper['u_up_level'] >= 1).sum())}, "
              f"ũ_down 층 ≥ 1이 {int((main_upper['u_down_level'] >= 1).sum())}회차다. 다른 설정은 회차가 적고, 이 분해로 갈리지 않는 회차가 있다(설정별 표).",
              f"- D 45 fps 100 ms: {d45_text} 다만 45 fps의 G는 5.556 ms이고 회차 안 위상 이동이 {d45['phase_range_ms'].min():.1f}~{d45['phase_range_ms'].max():.1f} ms라 "
              "한 주기에 가까운 회차가 있어, 회차 위상으로 C 비율을 가르기는 어렵다.", "",
              f"대조: 60/60 회차의 φ와 `per_run.csv` `phase_ms`(같은 계산, `analysis/common.py:37-47`)의 원형 차 최대 {check.max():.2e} ms. 경로 중앙값을 짝에서 다시 계산한 값과 `env_stats.json`의 차 최대 "
              f"{(data['path_recomputed_ms'] - data['path_ms']).abs().max():.2e} ms.", ""]
    d45.to_csv(OUT / "phase_d45.csv", index=False, encoding="utf-8")
    return write("phase_layers", lines, data)


def recheck_rtt_high(pr: pd.DataFrame) -> str:
    low = pr.groupby(["set_rtt_ms", "set_host_fps"])["rtt_ms"].transform("min")
    again = (pr["rtt_ms"] - low) > common.CLUSTER_GAP_MS
    sixty = pr["set_host_fps"] == 60
    return f"main2 190회차만으로 {int(again[sixty].sum())}/{int(sixty.sum())}, `rtt_high`와 다른 회차 {int((again != pr['rtt_high']).sum())}"


ITEMS = {1: item1, 2: item2, 3: item3, 4: item4, 5: item5, 6: item6}


NAMES = ["size", "large_interval", "loss_rtt", "appendix_a", "b400_r4", "phase_layers"]


def index() -> None:
    """있는 항목 md를 차례로 이어 s14.md를 만든다."""
    lines = ["# S14 최종 수정본용 값(main2·dfixed 기록, 새 측정 없음, 판정 아님)", "",
             "원자료 `Runs/main2_*`(판정과 같은 190회차 = `results/main2/per_run.csv`, `_redo*` 제외), 6번 참고로 `Runs/main2fx_DF_h45_*`. 11/6 측정(main)은 쓰지 않았다. "
             "만든 도구 `tools/s14/extract.py`, 계획 `docs/plans/S14_extract.md`(7절 변경 1~5). 1~4번은 필수, 5·6번은 선택이다. 지연은 왕복, 위치 cm, 시각 비교는 qpc.", ""]
    for name in NAMES:
        path = OUT / f"{name}.md"
        if path.exists():
            text = path.read_text(encoding="utf-8").splitlines()
            lines += ["#" + text[0], *text[1:], ""]
    (OUT / "s14.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--items", default="1,2,3,4")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    pr = per_run()
    for number in [int(x) for x in args.items.split(",")]:
        lines = ITEMS[number](pr)
        print("\n".join(lines))
    index()
    return 0


if __name__ == "__main__":
    sys.exit(main())
