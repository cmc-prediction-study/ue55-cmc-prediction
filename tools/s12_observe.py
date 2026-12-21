"""S12 4부: prereg-v2 7절의 미리 정한 관찰 O1~O4(판정 아님)와 측정 중 백그라운드 프로세스 확인.
정의는 docs/prereg_v2_supplement.md 7절 그대로다. 원자료와 analyze.py 결과(per_run.csv)를 읽기만 한다.
.venv/Scripts/python tools/s12_observe.py
 → results/main2/cause_h4_obs.md(.csv): O1·O2(main·main2), O3(main·main2·dfixed)  ― H4 원인 추적 표의 보충
 → results/main2/fixed_cmp/o4.md: O4 dfixed 대 main2 블록 D
 → results/main2_run/background.md: 접속 때 프로세스 목록의 OneDrive 계열과 프레임 지표(같은 조건끼리)
지연은 왕복, 시각은 qpc."""
import argparse
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
from cmclab import envstats  # noqa: E402
import s12_env_check  # noqa: E402

FRAME_MS = 1000 / 60          # O1 층 간격(60 fps 한 프레임)
SETS = {"main": "results/main", "main2": "results/main2"}


def table(head, rows) -> list[str]:
    def cell(value):
        if isinstance(value, float):
            return "-" if math.isnan(value) else f"{value:.2f}"
        return str(value)
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *["| " + " | ".join(cell(v) for v in row) + " |" for row in rows], ""]


def measured(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    return frame[frame["kind"] == "measure"].copy()


def _d_label(row) -> str:
    return f"D_h{int(row.set_host_fps)}_rtt{int(row.set_rtt_ms)}"


def paths_table(per_runs: dict[str, pd.DataFrame], root: Path) -> pd.DataFrame:
    """O1: 회차의 경로 시간 = envstats.paths(...)['path_ms']['median'](같은 함수). 기준 폰은 경로 표가 없어 빠진다."""
    rows = []
    for name, frame in per_runs.items():
        for item in frame.itertuples():
            path = envstats.paths(root / item.run_id)
            if path is None:
                continue
            rows.append({"set": name, "run_id": item.run_id, "condition_id": item.condition_id, "block": item.block,
                         "set_rtt_ms": int(item.set_rtt_ms), "set_host_fps": int(item.set_host_fps),
                         "set_loss_pct": int(item.set_loss_pct), "predict": item.predict, "path_ms": path["path_ms"]["median"],
                         "pairs": path["pairs"], "rtt_ms": item.rtt_ms, "rtt_high": bool(item.rtt_high),
                         "trip_excess_ms": getattr(item, "trip_excess_ms", np.nan)})
    data = pd.DataFrame(rows)
    key = ["set_rtt_ms", "set_host_fps", "set_loss_pct", "predict"]
    data["base_ms"] = data.groupby(key)["path_ms"].transform("min")      # main·main2를 합친 최솟값
    data["level"] = ((data["path_ms"] - data["base_ms"]) / FRAME_MS).round().astype(int)
    return data


def o1_lines(data: pd.DataFrame) -> list[str]:
    lines = ["## O1. 회차별 qpc 경로 시간의 층", "",
             "경로 시간 = 같은 타임스탬프의 이동 송신 → 호스트 New 수신 + 응답(ack·보정) 송신 → 클라이언트 수신의 중앙값(`envstats.paths`). "
             f"층 ℓ = round((경로 − 기준) / {FRAME_MS:.3f} ms), 기준 = 같은 설정(설정 왕복·호스트 fps·손실·폰 종류)의 main·main2 회차 최솟값. "
             "기준 폰 회차(블록 E baseline)는 경로 표가 없어 뺐다.", ""]
    key = ["set_rtt_ms", "set_host_fps", "set_loss_pct"]
    rows = []
    for values, group in data.groupby(key):
        cells = []
        for name in SETS:
            part = group[group["set"] == name]["level"].value_counts().sort_index()
            cells.append(", ".join(f"ℓ{level} {count}" for level, count in part.items()))
        rows.append([*values, round(group["base_ms"].iloc[0], 1), *cells])
    lines += ["### 설정별 층 분포(회차 수)", "", *table(["설정 왕복", "호스트 fps", "손실 %", "기준 ms", "main", "main2"], rows)]
    rows = []
    for condition, group in data.groupby("condition_id"):
        cells = []
        for name in SETS:
            part = group[group["set"] == name]["level"].value_counts().sort_index()
            cells.append(", ".join(f"ℓ{level} {count}" for level, count in part.items()) or "-")
        rows.append([condition, *cells])
    lines += ["### 조건별 층 분포(회차 수)", "", *table(["조건", "main", "main2"], rows)]
    share = data.groupby("set")["level"].apply(lambda s: (s > 0).mean())
    lines += [f"ℓ ≥ 1 회차 비율: " + ", ".join(f"{name} {share.get(name, float('nan')):.3f}" for name in SETS) + ".", ""]
    return lines


def o2_lines(data: pd.DataFrame) -> list[str]:
    lines = ["## O2. 층별 실측 왕복과 H4-3 trip − RTT", "",
             "실측 왕복 = `rtt_ms`(클라이언트 ExactPing 시행 구간 중앙값), trip − RTT = `trip_excess_ms`(H4-3 지표, 판정과 같은 함수). 평균(최소–최대).", ""]
    rows = []
    for (rtt, fps, loss, name, level), group in data.groupby(["set_rtt_ms", "set_host_fps", "set_loss_pct", "set", "level"]):
        rows.append([rtt, fps, loss, name, level, len(group),
                     f"{group['rtt_ms'].mean():.1f} ({group['rtt_ms'].min():.1f}–{group['rtt_ms'].max():.1f})",
                     f"{group['path_ms'].mean():.1f}", int(group["rtt_high"].sum())])
    lines += ["### 설정별(모든 블록, 기준 폰 제외)", "",
              *table(["설정 왕복", "호스트 fps", "손실 %", "세트", "층", "회차", "실측 왕복 ms", "경로 ms", "높은 무리"], rows)]
    d = data[data["block"].astype(str).str.contains("D")]
    rows = []
    for (rtt, fps, name, level), group in d.groupby(["set_rtt_ms", "set_host_fps", "set", "level"]):
        rows.append([f"D_h{fps}_rtt{rtt}", name, level, len(group), f"{group['rtt_ms'].mean():.1f}",
                     f"{group['trip_excess_ms'].mean():.2f} ({group['trip_excess_ms'].min():.2f}–{group['trip_excess_ms'].max():.2f})"])
    lines += ["### 블록 D(H4-3)", "", *table(["조건", "세트", "층", "회차", "실측 왕복 ms", "trip − RTT ms"], rows)]
    return lines


def o3_table(per_runs: dict[str, pd.DataFrame], root: Path) -> pd.DataFrame:
    """O3: 경계 프레임 b = F0 + ceil(0.1 × 설정 호스트 fps). s12_env_check.boundary(1부 2.2절)와 같은 계산."""
    out = []
    for name, frame in per_runs.items():
        summary, _ = s12_env_check.boundary(frame, root)
        summary.insert(0, "set", name)
        out.append(summary)
    data = pd.concat(out, ignore_index=True)
    for column in ("A", "B", "C", "k=b"):
        data[f"{column}_share"] = data[column] / data["gaps"]
    return data


def o3_lines(data: pd.DataFrame) -> list[str]:
    lines = ["## O3. 보정 뒤 0.1초가 처음 지난 프레임(경계 프레임)에 보정 대기 이동이 없었던 비율", "",
             "이어진 두 보낸 보정 F0, F1마다 b = F0 + ceil(0.1 × 설정 호스트 fps)(60 fps 6, 45 fps 5, 30 fps 3). b에 `corr_sent`면 A, `corr_dropped`면 B, "
             "`corr_*` 행이 없으면 C(보정 대기 이동 없음). k = F1 − F0. 시행 구간. dfixed는 호스트 고정 프레임(판정 아님).", ""]
    rows = [[f"D_h{int(r.fps)}_rtt{int(r.set_rtt)}", r.set, int(r.gaps), f"{r.C_share:.3f}", f"{r.A_share:.3f}", f"{r.B_share:.3f}",
             int(r["k=b"]), int(r["k=b+1"]), int(r["k>=b+2"]), int(r["k>b 이고 A"])]
            for _, r in data.sort_values(["fps", "set_rtt", "set"], ascending=[False, True, True]).iterrows()]
    lines += table(["조건", "세트", "간격", "C 비율", "A 비율", "B 비율", "k = b", "k = b+1", "k ≥ b+2", "k > b이면서 A(0이어야 함)"], rows)
    return lines


def o4_lines(main2: pd.DataFrame, fixed: pd.DataFrame, o3: pd.DataFrame) -> list[str]:
    lines = ["# O4. dfixed 대 main2 블록 D(판정 아님)", "",
             "dfixed = 블록 D 6조건 × 5회, 호스트에만 고정 프레임(`bUseFixedFrameRate`, `FixedFrameRate` = 호스트 fps), 클라이언트는 `t.MaxFPS` 60. "
             "main2 = 같은 조건의 본 측정(`t.MaxFPS`). **읽는 법(prereg-v2 6절):** 60·30 fps 경계 프레임 경과는 `t.MaxFPS`에서도 0.1 s와 µs 안이고 "
             "고정 프레임에서는 정확히 0.1 s(double)라, 보정 간격 비교(`float(월드 시각)` 차 > 0.1)를 float 반올림이 가른다. 아래 차이를 흔들림 효과로 읽지 않는다.", ""]
    rows = []
    d2 = main2[main2["block"].astype(str).str.contains("D")]
    for (fps, rtt), _ in sorted(d2.groupby(["set_host_fps", "set_rtt_ms"]), key=lambda item: (-item[0][0], item[0][1])):
        for name, frame in (("main2", d2), ("dfixed", fixed)):
            part = frame[(frame["set_host_fps"] == fps) & (frame["set_rtt_ms"] == rtt)]
            hist: dict[int, int] = {}
            for text in part["gap_frames_hist"].dropna():
                for key, value in json.loads(text).items():
                    hist[int(key)] = hist.get(int(key), 0) + int(value)
            share = o3[(o3["set"] == name) & (o3["fps"] == fps) & (o3["set_rtt"] == rtt)]
            rows.append([f"D_h{int(fps)}_rtt{int(rtt)}", name, len(part), json.dumps(dict(sorted(hist.items()))),
                         f"{part['gap_frames_mean'].mean():.3f}",
                         f"{part['trip_excess_ms'].mean():.2f} ({part['trip_excess_ms'].min():.2f}–{part['trip_excess_ms'].max():.2f})",
                         f"{part['rtt_ms'].mean():.1f}",
                         f"{share['C_share'].iloc[0]:.3f}" if len(share) else "-", f"{share['B_share'].iloc[0]:.3f}" if len(share) else "-"])
    lines += table(["조건", "세트", "회차", "보정 간격 분포(프레임: 개수, 합)", "간격 평균", "trip − RTT ms 평균(범위)", "실측 왕복 ms", "O3 C 비율", "O3 B 비율"], rows)
    return lines


def background(root: Path) -> tuple[pd.DataFrame, list[str]]:
    """접속 때(시행 전) 프로세스 목록(manifest procs_joined)의 OneDrive 계열과 env_stats 프레임 지표. 같은 조건끼리 비교한다."""
    rows = []
    for prefix in ("main2", "main2fx"):
        for run_dir in sorted(root.glob(f"{prefix}_*")):
            manifest_path, label_path = run_dir / "manifest.json", run_dir / "condition.json"
            if not manifest_path.exists() or not label_path.exists():
                continue
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            label = json.loads(label_path.read_text(encoding="utf-8"))
            names = {proc["name"] for proc in (manifest.get("procs_joined") or {}).get("processes", [])}
            stats_path = run_dir / "env_stats.json"
            stats = json.loads(stats_path.read_text(encoding="utf-8")) if stats_path.exists() else None
            row = {"set": prefix, "run_id": run_dir.name, "condition_id": label["condition_id"], "verdict": label.get("verdict"),
                   "started_at": manifest.get("started_at"), "invocation": label.get("invocation"),
                   "sync_service": "OneDrive.Sync.Service" in names, "onedrive_app": "OneDrive" in names,
                   "onedrive_names": ",".join(sorted(name for name in names if re.match(r"(?i)onedrive", name)))}
            if stats:
                for role in ("host", "client"):
                    frames = stats["frames"][role]
                    real = frames["real_ms"]
                    # 느린 프레임: 등록 다시 측정 규칙 R2와 같은 잣대(60·45 fps는 25 ms, 30 fps는 50 ms 초과)
                    slow = frames["over_50ms"] if frames.get("fps", 60) <= 30 else frames["over_25ms"]
                    row |= {f"{role}_sd_ms": real["sd"], f"{role}_p99_ms": real["p99"], f"{role}_max_ms": real["max"], f"{role}_slow": slow}
            rows.append(row)
    data = pd.DataFrame(rows)
    data["group"] = np.where(data["sync_service"], "Sync.Service", np.where(data["onedrive_app"], "OneDrive 앱", "없음"))
    valid = data[(data["verdict"] == "valid") & data["host_sd_ms"].notna()]
    metrics = ["host_sd_ms", "host_p99_ms", "host_max_ms", "host_slow", "client_sd_ms", "client_p99_ms", "client_max_ms", "client_slow"]
    lines = ["# 측정 중 백그라운드 프로세스(OneDrive 계열)와 프레임 지표(판정 아님)", "",
             "접속 뒤·시행 전 프로세스 목록(`manifest.json` `procs_joined`, 모든 프로세스 이름)으로 나눴다. 금지 목록(`envs/processes.yaml`)의 `OneDrive`는 "
             "이름 전체 일치라 `OneDrive.Sync.Service`는 금지·경고 점검에 걸리지 않았다. 프레임 지표는 회차의 `env_stats.json`(시행 구간 실시간 간격). "
             "`*_slow`는 느린 프레임 수로, 등록 규칙 R2와 같이 60·45 fps는 25 ms, 30 fps는 50 ms를 넘는 프레임이다. "
             "무리는 실행기 호출(시간대)과 겹친다: 없음 = 11/9 저녁 호출과 11/10 05:16 전, Sync.Service = 00:33–03:17 호출.", ""]
    span = data.groupby(["set", "group"]).agg(runs=("run_id", "size"), first=("started_at", "min"), last=("started_at", "max")).reset_index()
    lines += table(["세트", "무리", "회차(시도)", "처음 시작", "마지막 시작"], span.values.tolist())
    by_inv = data.groupby(["set", "invocation", "group"]).size().reset_index(name="runs")
    lines += ["실행기 호출별:", "", *table(["세트", "호출 시작", "무리", "회차(시도)"], by_inv.values.tolist())]
    summary = valid.groupby("group")[metrics].agg(["median", "max"]).round(3)
    rows = [[group, *[summary.loc[group, (metric, stat)] for metric in metrics for stat in ("median", "max")]] for group in summary.index]
    head = ["무리"] + [f"{metric} {stat}" for metric in metrics for stat in ("중앙값", "최대")]
    lines += ["### 무리별(유효 회차 전체, 조건이 섞임)", "", *table(head, rows)]
    paired = []
    for condition, group in valid[valid["set"] == "main2"].groupby("condition_id"):
        with_sync, without = group[group["group"] == "Sync.Service"], group[group["group"] == "없음"]
        if len(with_sync) and len(without):
            paired.append({"condition_id": condition, "n_sync": len(with_sync), "n_none": len(without),
                           **{f"d_{metric}": with_sync[metric].mean() - without[metric].mean() for metric in metrics}})
    paired = pd.DataFrame(paired)
    if not paired.empty:
        lines += ["### 같은 조건끼리: Sync.Service 있던 회차 평균 − 없던 회차 평균(main2, 유효 회차)", "",
                  f"두 무리가 모두 있는 조건 {len(paired)}개. 값은 조건별 차의 중앙값(범위).", ""]
        rows = [[metric, f"{paired[f'd_{metric}'].median():.3f}", f"{paired[f'd_{metric}'].min():.3f} ~ {paired[f'd_{metric}'].max():.3f}",
                 int((paired[f"d_{metric}"] > 0).sum())] for metric in metrics]
        lines += table(["지표", "차 중앙값", "범위", "있던 쪽이 큰 조건 수"], rows)
    return data, lines


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=REPO / "Runs")
    args = parser.parse_args()
    per_runs = {name: measured(REPO / path / "per_run.csv") for name, path in SETS.items()}
    fixed = measured(REPO / "results/main2/fixed_cmp/per_run.csv")

    paths = paths_table(per_runs, args.root)
    paths.to_csv(REPO / "results/main2/cause_h4_obs_paths.csv", index=False, encoding="utf-8")
    o3 = o3_table(per_runs | {"dfixed": fixed}, args.root)
    o3.to_csv(REPO / "results/main2/cause_h4_obs_o3.csv", index=False, encoding="utf-8")
    lines = ["# H4 원인 추적 보충: 미리 정한 관찰 O1~O3(판정 아님)", "",
             "정의는 `docs/prereg_v2_supplement.md` 7절(태그 `prereg-v2`, main2 값을 보기 전에 정함). 판정 값은 `judgment.md`, 기존 원인 표는 `cause_h4.md`"
             "(main은 `results/main/cause_h4.md`). 지연은 왕복, 시각은 qpc. 도구 `tools/s12_observe.py`, 원자료 `cause_h4_obs_paths.csv`, `cause_h4_obs_o3.csv`.", ""]
    lines += o1_lines(paths) + o2_lines(paths) + o3_lines(o3)
    (REPO / "results/main2/cause_h4_obs.md").write_text("\n".join(lines), encoding="utf-8")
    (REPO / "results/main2/fixed_cmp/o4.md").write_text("\n".join(o4_lines(per_runs["main2"], fixed, o3)), encoding="utf-8")
    data, lines = background(args.root)
    data.to_csv(REPO / "results/main2_run/background.csv", index=False, encoding="utf-8")
    (REPO / "results/main2_run/background.md").write_text("\n".join(lines), encoding="utf-8")
    print("→ results/main2/cause_h4_obs.md, results/main2/fixed_cmp/o4.md, results/main2_run/background.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
