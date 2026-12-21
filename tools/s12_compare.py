"""S12 4부: 환경 점검 전 측정(main) 대 main2. 판정은 main2만이고 이 표는 대조다(docs/prereg_v2_supplement.md 8절).
.venv/Scripts/python tools/s12_compare.py → results/main2/compare_pre_env.md
읽는 것: results/{main,main2}/(judgment.csv, hypotheses.csv, rtt.csv, per_condition.csv, per_run.csv), results/env_check/frames.csv(main),
results/main2/cause_h4_obs_paths.csv(s12_observe.py), Runs/main2_*(manifest·condition·env_stats), Runs/{main,main2}_summary.txt. 지연은 왕복."""
import json
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import s12_env_check  # noqa: E402

MAIN, MAIN2, RUNS = REPO / "results" / "main", REPO / "results" / "main2", REPO / "Runs"
BLOCK_METRICS = {"A": [("corr_decided_per_min_mean", "보정 결정/분"), ("corr_sent_per_min_mean", "보낸 보정/분"), ("corr_dropped_mean", "버린 보정")],
                 "B": [("rtt_ms_mean", "실측 왕복 ms"), ("replay_mean_all_mean", "보정당 재실행(0 포함)"), ("post_error_last_cm_max_mean", "펄스 끝 직후 오차 최대 cm")],
                 "C": [("corr_decided_per_min_mean", "보정 결정/분"), ("corr_sent_per_min_mean", "보낸 보정/분"), ("loss_linked_wide_mean", "보정으로 이어진 손실(넓은 창)")],
                 "D": [("rtt_ms_mean", "실측 왕복 ms"), ("gap_frames_mean_mean", "보정 간격 프레임"), ("trip_excess_ms_mean", "trip − RTT ms")],
                 "E": [("rtt_ms_mean", "실측 왕복 ms"), ("reaction_ms_mean", "반응 지연 ms")]}


def fmt(value, digits=3) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}g}" if abs(value) < 1e-3 and value != 0 else f"{value:.{digits}f}".rstrip("0").rstrip(".") or "0"
    return str(value)


def table(head, rows) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *["| " + " | ".join(fmt(v) for v in row) + " |" for row in rows], ""]


def judgment_lines() -> list[str]:
    hyp = {name: pd.read_csv(path / "hypotheses.csv").set_index("hypothesis") for name, path in (("main", MAIN), ("main2", MAIN2))}
    lines = ["## 1. 판정", "", "판정은 main2다. main은 환경 점검 전 측정이고 결과를 이미 보았다(prereg-v2 3절). 코드는 같다(S11, `64f393c`).", ""]
    lines += table(["가설", "main", "main2", "main2 통과/항목"],
                   [[h, hyp["main"].loc[h, "verdict"], hyp["main2"].loc[h, "verdict"], f"{hyp['main2'].loc[h, 'passed']}/{hyp['main2'].loc[h, 'items']}"]
                    for h in hyp["main2"].index])
    a, b = pd.read_csv(MAIN / "judgment.csv"), pd.read_csv(MAIN2 / "judgment.csv")
    merged = a[["id", "text", "value", "status"]].merge(b[["id", "value", "status", "n_runs", "n_events"]], on="id", suffixes=("_main", "_main2"))
    rows = [[r.id, r.text, fmt(r.value_main, 4), r.status_main, fmt(r.value_main2, 4), r.status_main2,
             "같음" if r.status_main == r.status_main2 else "**갈림**"] for r in merged.itertuples()]
    lines += ["### 20항목", "", *table(["항목", "기준", "main 값", "main", "main2 값", "main2", "통과 여부"], rows)]
    return lines


def rtt_lines() -> list[str]:
    a, b = pd.read_csv(MAIN / "rtt.csv"), pd.read_csv(MAIN2 / "rtt.csv")
    merged = a.merge(b, on=["set_rtt_ms", "set_host_fps"], suffixes=("_main", "_main2"))
    rows = [[int(r.set_rtt_ms), int(r.set_host_fps), int(r.runs_main), f"{r.median_ms_main:.1f} ({r.min_ms_main:.1f}–{r.max_ms_main:.1f})",
             int(r.high_runs_main), f"{r.median_ms_main2:.1f} ({r.min_ms_main2:.1f}–{r.max_ms_main2:.1f})", int(r.high_runs_main2)]
            for r in merged.itertuples()]
    return ["## 2. 실측 왕복(ExactPing 회차 중앙값의 중앙값, 범위)", "", "`rtt.csv`(s11_tables). 높은 무리 = `rtt_high`(판정에 쓰지 않음).", "",
            *table(["설정 왕복", "호스트 fps", "회차", "main ms", "main 높은 무리", "main2 ms", "main2 높은 무리"], rows)]


def block_lines() -> list[str]:
    a = pd.read_csv(MAIN / "per_condition.csv").set_index("condition")
    b = pd.read_csv(MAIN2 / "per_condition.csv").set_index("condition")
    lines = ["## 3. 블록 핵심 지표(조건 평균, 5회차)", ""]
    for block, metrics in BLOCK_METRICS.items():
        names = [name for name in b.index if block in str(b.loc[name, "block"]).split(",")]
        rows = []
        for name in names:
            row = [name]
            for column, _ in metrics:
                x, y = a.loc[name, column] if name in a.index else float("nan"), b.loc[name, column]
                row += [fmt(float(x)), fmt(float(y))]
            rows.append(row)
        head = ["조건"] + [f"{text} {side}" for _, text in metrics for side in ("main", "main2")]
        lines += [f"### 블록 {block}", "", *table(head, rows)]
    return lines


def placement_summary() -> dict:
    out = {"runs": 0, "priority_ok": 0, "mask_ok": 0, "outside_after_0": 0, "escape_runs": 0, "escape_in_trial_runs": 0, "cores8": 0,
           "host_fixed_max": 0.0, "client_fixed_max": 0.0}
    for run_dir in sorted(RUNS.glob("main2_*")):
        label_path = run_dir / "condition.json"
        if not label_path.exists() or json.loads(label_path.read_text(encoding="utf-8")).get("verdict") != "valid":
            continue
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        out["runs"] += 1
        placed, threads = manifest.get("placement") or {}, manifest.get("threads") or {}
        out["priority_ok"] += all((placed.get(r) or {}).get("priority_class") == 128 for r in ("host", "client"))
        out["mask_ok"] += (placed.get("host") or {}).get("process_mask") == 0x0000FF and (placed.get("client") or {}).get("process_mask") == 0x00FF00
        out["outside_after_0"] += all((threads.get(r) or {}).get("outside_after", 1) == 0 for r in ("host", "client"))
        escapes = [item for r in ("host", "client") for item in ((manifest.get("thread_watch") or {}).get(r) or {}).get("escapes", [])]
        trial = manifest.get("trial") or {}
        out["escape_runs"] += bool(escapes)
        out["escape_in_trial_runs"] += any(trial and trial["start_qpc_s"] <= e["qpc_s"] <= trial["end_qpc_s"] for e in escapes)
        logs = [(run_dir / f"{r}.log").read_text(encoding="utf-8-sig", errors="replace") for r in ("host", "client")]
        out["cores8"] += all("Cores=8" in text for text in logs)
        stats = json.loads((run_dir / "env_stats.json").read_text(encoding="utf-8"))
        out["host_fixed_max"] = max(out["host_fixed_max"], stats["frames"]["host"]["fixed_share"])
        out["client_fixed_max"] = max(out["client_fixed_max"], stats["frames"]["client"]["fixed_share"])
    return out


def env_lines() -> list[str]:
    lines = ["## 4. 실행 환경", ""]
    main_frames = pd.read_csv(REPO / "results" / "env_check" / "frames.csv")
    per_run2 = pd.read_csv(MAIN2 / "per_run.csv")
    main2_frames, _ = s12_env_check.frames(per_run2[per_run2["kind"] == "measure"], RUNS)
    merged = main_frames.merge(main2_frames, on=["role", "fps"], suffixes=("_main", "_main2"))
    rows = [[r.role, int(r.fps), f"{r.sd_ms_main:.3f}", f"{r.sd_ms_main2:.3f}", f"{r.p99_ms_main:.2f}", f"{r.p99_ms_main2:.2f}",
             f"{r.max_ms_main:.1f}", f"{r.max_ms_main2:.1f}", f"{r.run_sd_max_ms_main:.3f}", f"{r.run_sd_max_ms_main2:.3f}"]
            for r in merged.itertuples()]
    lines += ["### 4.1 프레임 간격(시행 구간, 회차를 합침)", "",
              "`real_delta_s` = 이웃한 두 프레임의 `OnWorldPreActorTick` 시점 qpc 차(`Source/CmcLab/CmcLabRunSubsystem.cpp:310-312`, 엔진 `LevelTick.cpp:1421`).", "",
              *table(["역할", "fps", "sd main", "sd main2", "99% main", "99% main2", "최대 main", "최대 main2", "회차 sd 최대 main", "회차 sd 최대 main2"], rows)]
    a, b = pd.read_csv(MAIN / "per_run.csv"), per_run2
    rows = []
    for name, frame in (("main", a), ("main2", b)):
        frame = frame[frame["kind"] == "measure"]
        slow = frame.apply(lambda r: r["host_over_50ms"] if r["set_host_fps"] == 30 else r["host_over_25ms"], axis=1)
        rows.append([name, len(frame), int((slow > 0).sum()), int(slow.sum()), f"{frame['host_frame_max_ms'].max():.1f}",
                     f"{frame['client_frame_max_ms'].max():.1f}", f"{frame['align_offset_spread_ms'].median():.2f}",
                     f"{frame['align_offset_spread_ms'].max():.2f}", f"{frame['align_host_event_error_ms'].max():.2f}",
                     f"{frame['fg_left_ratio'].max():.3f}"])
    lines += ["### 4.2 느린 프레임·정렬·앞 창(유효 회차)", "", "느린 프레임은 등록 규칙 R2의 잣대(60·45 fps 25 ms, 30 fps 50 ms 초과).", "",
              *table(["세트", "회차", "느린 프레임 있는 회차", "느린 프레임 합", "호스트 최대 ms", "클라 최대 ms", "정렬 퍼짐 중앙값 ms", "정렬 퍼짐 최대 ms",
                      "정렬 사건 오차 최대 ms", "앞 창 이탈 최대"], rows)]
    paths = pd.read_csv(MAIN2 / "cause_h4_obs_paths.csv")
    paths["ping_minus_path"] = paths["rtt_ms"] - paths["path_ms"]
    rows = [[name, len(g), f"{g['ping_minus_path'].median():.2f}", f"{g['ping_minus_path'].std():.2f}", f"{(g['level'] > 0).mean():.3f}"]
            for name, g in paths.groupby("set")]
    lines += ["### 4.3 ExactPing − qpc 경로(기준 폰 제외 회차)", "", *table(["세트", "회차", "차 중앙값 ms", "차 sd", "층 ℓ ≥ 1 비율"], rows)]
    place = placement_summary()
    lines += ["### 4.4 main2 적용 확인(유효 회차)", "",
              f"- 회차 {place['runs']}: 우선순위 HIGH(128) {place['priority_ok']}, 프로세스 마스크 호스트 `0x0000FF`·클라이언트 `0x00FF00` {place['mask_ok']}, "
              f"접속 뒤 다시 건 뒤 밖 스레드 0 {place['outside_after_0']}, 로그 `Cores=8` {place['cores8']}.",
              f"- 측정 중 1초 확인에서 이탈이 있었던 회차 {place['escape_runs']}(그중 시행 구간 안 {place['escape_in_trial_runs']}).",
              f"- 고정 프레임 꺼짐 확인: 10 ns 비율 최대 호스트 {place['host_fixed_max']:.4f}, 클라이언트 {place['client_fixed_max']:.4f}(기준 ≤ 0.01).", ""]
    for name in ("main", "main2"):
        path = RUNS / f"{name}_summary.txt"
        if path.exists():
            lines.append(f"- `{path.name}` 첫 줄: {path.read_text(encoding='utf-8').splitlines()[0]}")
    lines.append("")
    return lines


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    lines = ["# 환경 점검 전 측정(main) 대 main2", "",
             "main = 2026-11-06 본 측정(환경 점검 전 측정, 판정에 쓰지 않음), main2 = 2026-11-09~10 본 측정(판정). 조건·시드·DLL·판정 코드는 같고 "
             "실행 환경만 다르다(`docs/prereg_v2_supplement.md` 2절). 도구 `tools/s12_compare.py`. 지연은 왕복.", ""]
    lines += judgment_lines() + rtt_lines() + block_lines() + env_lines()
    (MAIN2 / "compare_pre_env.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"→ {MAIN2 / 'compare_pre_env.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
