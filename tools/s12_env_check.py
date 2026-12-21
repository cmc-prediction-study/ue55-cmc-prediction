"""S12 1부 2·3번(판정 아님): main 기록으로 프레임 흔들림, D 60/30 fps 경계 프레임, 손실과 실측 왕복.
.venv/Scripts/python tools/s12_env_check.py [--main results/main] → results/env_check/{frames,boundary,loss}.{csv,md}
시각은 qpc, 월드 시각은 호스트 frame 표의 끝 값. 지연은 왕복."""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
from cmclab import envstats  # noqa: E402

BOUNDARY = {60: 6, 30: 3, 45: 5}


def table(head, rows) -> list[str]:
    def cell(value):
        if isinstance(value, float):
            return "-" if pd.isna(value) else f"{value:.3f}"
        return str(value)
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *["| " + " | ".join(cell(v) for v in row) + " |" for row in rows], ""]


def frames(per_run: pd.DataFrame, root: Path) -> tuple[pd.DataFrame, list[str]]:
    pooled, rows = {}, []
    for item in per_run.itertuples():
        for role in ("host", "client"):
            t = envstats.trial_frames(root / item.run_id, role)
            real = t["real_delta_s"].iloc[1:].to_numpy() * 1e3
            world = t["delta_s"].iloc[1:].to_numpy() * 1e3
            fps = int(item.set_host_fps if role == "host" else item.set_client_fps)
            pooled.setdefault((role, fps), {"real": [], "world": [], "sd": []})
            pooled[(role, fps)]["real"].append(real)
            pooled[(role, fps)]["world"].append(world)
            pooled[(role, fps)]["sd"].append(real.std(ddof=1))
    for (role, fps), data in sorted(pooled.items()):
        real, world, sds = np.concatenate(data["real"]), np.concatenate(data["world"]), np.array(data["sd"])
        rows.append({"role": role, "fps": fps, "runs": len(sds), "frames": real.size, "nominal_ms": 1000 / fps,
                     "mean_ms": real.mean(), "sd_ms": real.std(ddof=1), "p1_ms": np.percentile(real, 1), "p99_ms": np.percentile(real, 99),
                     "max_ms": real.max(), "run_sd_median_ms": np.median(sds), "run_sd_max_ms": sds.max(),
                     "over_1_5x": float((real > 1.5 * 1000 / fps).mean()), "world_mean_ms": world.mean(), "world_sd_ms": world.std(ddof=1),
                     "world_minus_nominal_median_us": float(np.median(world - 1000 / fps) * 1e3)})
    frame = pd.DataFrame(rows)
    lines = ["## 2.1 프레임 시간 분포(main 190회차, 시행 구간)", "",
             "실시간 간격(`real_delta_s`, 행을 쓴 자리의 qpc 차)과 월드 간격(`delta_s`, 엔진 DeltaTime). 회차를 합친 값과 회차별 표준편차.", ""]
    lines += table(["역할", "fps", "회차", "프레임", "평균 ms", "sd ms", "1% ms", "99% ms", "최대 ms", "회차 sd 중앙값", "회차 sd 최대",
                    "1.5배 넘는 비율", "월드 sd ms", "월드 − 1/fps 중앙값 µs"],
                   [[r.role, r.fps, r.runs, r.frames, r.mean_ms, r.sd_ms, r.p1_ms, r.p99_ms, r.max_ms, r.run_sd_median_ms, r.run_sd_max_ms,
                     r.over_1_5x, r.world_sd_ms, r.world_minus_nominal_median_us] for r in frame.itertuples()])
    return frame, lines


def boundary(per_run: pd.DataFrame, root: Path) -> tuple[pd.DataFrame, list[str]]:
    """보낸 보정 F0 다음 보정까지 k프레임. 경계 프레임 b = F0 + 6(60 fps), 3(30), 5(45)에서 무슨 일이 있었는지."""
    rows = []
    d_runs = per_run[per_run["block"].astype(str).str.contains("D")]
    for item in d_runs.itertuples():
        fps = int(item.set_host_fps)
        b = BOUNDARY[fps]
        run_dir = root / item.run_id
        frame = envstats.trial_frames(run_dir, "host").set_index("frame")["world_s"]
        send = pd.read_csv(run_dir / "host_srv_send.csv")
        send = send[send["frame"].isin(frame.index)]
        corr = send[send["result"].str.startswith("corr")]
        sent = corr[corr["result"] == "corr_sent"]["frame"].to_numpy()
        by_frame = {f: g for f, g in corr.groupby("frame")}
        for f0, f1 in zip(sent[:-1], sent[1:]):
            fb = f0 + b
            if fb not in frame.index:
                continue
            rows_b = by_frame.get(fb)
            if rows_b is not None and (rows_b["result"] == "corr_sent").any():
                kind = "A 보냄"
            elif rows_b is not None:
                kind = "B 대기 보정 있으나 간격 미달"
            else:
                kind = "C 보정 대기 이동 없음"
            w0, wb = frame[f0], frame[fb]
            elapsed = wb - w0
            elapsed32 = float(np.float32(wb) - np.float32(w0))
            since = float(rows_b["since_adj_s"].iloc[0]) if rows_b is not None else np.nan
            threshold = float(rows_b["threshold_s"].iloc[0]) if rows_b is not None else 0.1
            rows.append({"run_id": item.run_id, "fps": fps, "set_rtt": int(item.set_rtt_ms), "b": b, "k": int(f1 - f0), "kind": kind,
                         "elapsed_us_over": (elapsed - threshold) * 1e6, "elapsed32_us_over": (elapsed32 - threshold) * 1e6,
                         "since_us_over": (since - threshold) * 1e6, "threshold": threshold,
                         "double_over": elapsed > threshold, "float_over": elapsed32 > np.float32(threshold)})
    data = pd.DataFrame(rows)
    lines = ["## 2.2 D 경계 프레임(main 블록 D 25회차 + A_mbase_a01 = D_h60_rtt100 5회차)", "",
             "보낸 보정 F0 다음 보정까지 호스트 프레임 수 k. 경계 프레임 b = F0 + 6(60 fps)·3(30 fps)·5(45 fps). b에서: "
             "A = 보정을 보냈다, B = 보정 대기 이동은 왔으나 `since_adj_s ≤ 임계`(`corr_dropped`), C = 보정 대기 이동이 오지 않았다(호출 없음·ack·none). "
             "경과는 frame 표 월드 시각의 차(double)와 float32로 바꾼 뒤의 차(CMC와 같은 계산, `CMC.cpp:10788`, `10814`).", ""]
    summary = []
    for (fps, rtt), g in data.groupby(["fps", "set_rtt"]):
        b = BOUNDARY[fps]
        at_b = (g["k"] == b)
        summary.append({"fps": fps, "set_rtt": rtt, "gaps": len(g), "k=b": int(at_b.sum()), "k=b+1": int((g["k"] == b + 1).sum()),
                        "k>=b+2": int((g["k"] >= b + 2).sum()), "A": int((g["kind"].str[0] == "A").sum()),
                        "B": int((g["kind"].str[0] == "B").sum()), "C": int((g["kind"].str[0] == "C").sum()),
                        "k=b 이고 A": int((at_b & (g["kind"].str[0] == "A")).sum()),
                        "k>b 이고 A": int((~at_b & (g["kind"].str[0] == "A")).sum()),
                        "B 중 double은 넘음": int(((g["kind"].str[0] == "B") & g["double_over"]).sum()),
                        "B 중 float도 넘음": int(((g["kind"].str[0] == "B") & g["float_over"]).sum()),
                        "C 중 float 넘음": int(((g["kind"].str[0] == "C") & g["float_over"]).sum())})
    summary = pd.DataFrame(summary)
    lines += table(list(summary.columns), summary.values.tolist())
    over = data.groupby("fps")["elapsed_us_over"]
    summary = summary.merge(pd.DataFrame({"elapsed_us_over_median": over.median(), "elapsed_us_over_p95": over.quantile(.95)}),
                            left_on="fps", right_index=True)
    for fps in sorted(data["fps"].unique()):
        g = data[data["fps"] == fps]
        lines.append(f"- {fps} fps 경계 프레임 경과 − 임계(µs, double): 중앙값 {g['elapsed_us_over'].median():.1f}, "
                     f"5–95% {g['elapsed_us_over'].quantile(.05):.1f} ~ {g['elapsed_us_over'].quantile(.95):.1f}. "
                     f"float32: 중앙값 {g['elapsed32_us_over'].median():.1f}, 0 이하 비율 {(g['elapsed32_us_over'] <= 0).mean():.3f}. "
                     f"`since_adj_s`(B·A 행) − 임계 중앙값 {g['since_us_over'].median():.1f}")
    lines.append("")
    return summary, lines   # 간격마다의 행(약 1만 4천 행)은 커밋하지 않고 요약만 남긴다


def loss(per_run: pd.DataFrame, root: Path) -> tuple[pd.DataFrame, list[str]]:
    rows = []
    for item in per_run[per_run["block"].astype(str).str.contains("C")].itertuples():
        stats = envstats.summarize(root / item.run_id)
        path = stats["paths"] or {}
        rows.append({"run_id": item.run_id, "loss": int(item.set_loss_pct), "input": item.condition_id.split("_", 2)[2],
                     "exact_ping_client": stats["ping"]["client"]["median"], "exact_ping_host": stats["ping"]["host"]["median"],
                     "rtt_ms": item.rtt_ms, "rtt_high": bool(getattr(item, "rtt_high", False)),
                     "distinct_ping": stats["ping"]["client"]["distinct"], "path_median": (path.get("path_ms") or {}).get("median"),
                     "up_median": (path.get("up_ms") or {}).get("median"), "down_median": (path.get("down_ms") or {}).get("median"),
                     "path_p95": (path.get("path_ms") or {}).get("p95"), "pairs": path.get("pairs")})
    data = pd.DataFrame(rows)
    data["ping_minus_path"] = data["exact_ping_client"] - data["path_median"]
    group = data.groupby("loss").agg(runs=("run_id", "size"), exact_ping_mean=("exact_ping_client", "mean"),
                                     exact_ping_min=("exact_ping_client", "min"), exact_ping_max=("exact_ping_client", "max"),
                                     rtt_high=("rtt_high", "sum"), path_mean=("path_median", "mean"), up_mean=("up_median", "mean"),
                                     down_mean=("down_median", "mean"), pairs_mean=("pairs", "mean"),
                                     ping_minus_path_mean=("ping_minus_path", "mean"), ping_minus_path_sd=("ping_minus_path", "std"))
    lines = ["## 3.1 블록 C 손실별 실측 왕복과 qpc 경로 시간(main 45회차, 설정 왕복 100 ms)", "",
             "ExactPing = 클라이언트 `exact_ping_ms`의 시행 구간 중앙값(회차 값 `rtt_ms`와 같은 계산). 경로 = 같은 타임스탬프의 이동 송신 → 호스트 수신(올라감) + "
             "호스트 응답 송신 → 클라이언트 수신(내려감), 모두 qpc. 높은 무리 = `per_run.csv`의 `rtt_high`(판정에 쓰지 않음). "
             "엔진 안 핑 표본 수는 기록이 없다(1초 버킷당 앞 7개만 받음, `PlayerState.cpp:66`). 대신 경로 짝 수를 적는다.", ""]
    lines += table(["손실 %", "회차", "ExactPing 평균", "최소", "최대", "높은 무리", "경로 평균", "올라감", "내려감", "짝 수 평균",
                    "ExactPing − 경로 평균", "그 sd"],
                   [[loss_, *[float(v) if not isinstance(v, (int, np.integer)) else int(v) for v in r]] for loss_, r in
                    zip(group.index, group.values.tolist())])
    by_input = data.groupby(["loss", "input"])[["exact_ping_client", "path_median", "ping_minus_path"]].mean().reset_index()
    lines += table(["손실 %", "입력", "ExactPing", "경로", "차"], by_input.values.tolist())
    return data, lines


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--main", type=Path, default=REPO / "results" / "main")
    parser.add_argument("--root", type=Path, default=REPO / "Runs")
    parser.add_argument("--out", type=Path, default=REPO / "results" / "env_check")
    args = parser.parse_args()
    per_run = pd.read_csv(args.main / "per_run.csv")
    per_run = per_run[per_run["kind"] == "measure"]
    args.out.mkdir(parents=True, exist_ok=True)
    shown = args.main.resolve().relative_to(REPO).as_posix() if args.main.resolve().is_relative_to(REPO) else args.main.as_posix()
    out_lines = ["# S12 1부 2·3번 표(main 기록, 판정 아님)", "", f"원자료 `Runs/main_*`, 회차 목록 `{shown}/per_run.csv`(measure {len(per_run)}회차). "
                 "만든 도구 `tools/s12_env_check.py`.", ""]
    for name, func in (("frames", frames), ("boundary", boundary), ("loss", loss)):
        data, lines = func(per_run, args.root)
        data.to_csv(args.out / f"{name}.csv", index=False, encoding="utf-8")
        (args.out / f"{name}.md").write_text("\n".join(lines), encoding="utf-8")
        out_lines += lines
    (args.out / "env_check.md").write_text("\n".join(out_lines), encoding="utf-8")
    print("\n".join(out_lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
