"""S12 4부 추가 확인 두 가지(판정 아님). 원자료와 분석 결과를 읽기만 한다.
.venv/Scripts/python tools/s12_extra.py
 → results/main2_run/onedrive_app.md: OneDrive 앱(05:16:34 시작) 뒤 회차 수와 같은 조건끼리 프레임 지표, 이벤트 로그 발췌
 → results/main2/large_corrections.md(.csv): 큰 보정(15 cm 초과, CMC.cpp:694·10310)의 조건·회차·크기·시각, H1 ②에서 빠진 조건,
   main A_mhigh_a01_r1·B_rtt400_r5와 나란히, 두 측정의 B_rtt400_r5 비교
background.csv는 tools/s12_observe.py가 낸 것(접속 때 프로세스 목록과 env_stats 프레임 지표)."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
RUNS = REPO / "Runs"
METRICS = ["host_sd_ms", "host_p99_ms", "host_max_ms", "host_slow", "client_sd_ms", "client_p99_ms", "client_max_ms", "client_slow"]
EVENTLOG = REPO / "results" / "main2_run" / "eventlog_20261110_0510_0520.txt"


def table(head, rows) -> list[str]:
    def cell(value):
        if isinstance(value, float):
            return "-" if np.isnan(value) else f"{value:.3f}".rstrip("0").rstrip(".")
        return str(value)
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *["| " + " | ".join(cell(v) for v in row) + " |" for row in rows], ""]


def paired(valid: pd.DataFrame, with_group: str, without_group: str) -> pd.DataFrame:
    """같은 조건끼리 with 무리 평균 − without 무리 평균(s12_observe.background와 같은 방법)."""
    rows = []
    for condition, group in valid.groupby("condition_id"):
        a, b = group[group["group"] == with_group], group[group["group"] == without_group]
        if len(a) and len(b):
            rows.append({"condition_id": condition, "n_with": len(a), "n_without": len(b),
                         **{f"d_{m}": a[m].mean() - b[m].mean() for m in METRICS}})
    return pd.DataFrame(rows)


def stats_row(run_dir: Path) -> dict:
    stats = json.loads((run_dir / "env_stats.json").read_text(encoding="utf-8"))
    out = {}
    for role in ("host", "client"):
        frames = stats["frames"][role]
        slow = frames["over_50ms"] if frames.get("fps", 60) <= 30 else frames["over_25ms"]
        out |= {f"{role}_sd_ms": frames["real_ms"]["sd"], f"{role}_p99_ms": frames["real_ms"]["p99"],
                f"{role}_max_ms": frames["real_ms"]["max"], f"{role}_slow": slow}
    return out


def onedrive_lines() -> list[str]:
    data = pd.read_csv(REPO / "results" / "main2_run" / "background.csv")
    lines = ["# OneDrive 앱(2026-11-10 05:16:34 시작) 뒤 회차와 프레임 지표(판정 아님)", "",
             "무리는 접속 뒤·시행 전 프로세스 목록(`procs_joined`)으로 나눴다(`tools/s12_observe.py`와 같다). 프레임 지표는 회차의 `env_stats.json` "
             "(시행 구간 실시간 간격). 느린 프레임은 R2 잣대(60·45 fps 25 ms, 30 fps 50 ms 초과). 도구 `tools/s12_extra.py`.", ""]
    rows = []
    for name in ("main2", "main2fx"):
        part = data[data["set"] == name]
        app = part[part["onedrive_app"]]
        rows.append([name, len(part), len(app), int((app["verdict"] == "valid").sum()), int((app["verdict"] == "rerun").sum()),
                     app["started_at"].min()[11:19] if len(app) else "-", app["started_at"].max()[11:19] if len(app) else "-"])
    lines += ["## 1. OneDrive 앱이 떠 있는 채로 돈 회차(시도)", "",
              *table(["세트", "시도 전체", "OneDrive 앱 있음", "그중 유효", "그중 다시 측정", "처음 시작", "마지막 시작"], rows)]
    started = data[(data["run_id"] == "main2_C_l5_rotate_r5_redo1")]
    if len(started):
        lines += [f"- OneDrive 앱은 `main2_C_l5_rotate_r5` 첫 시도(05:15:36 시작, 접속 때 목록에는 없음)의 시행 중에 떴고, 실행기가 그 시도를 "
                  f"다시 측정했다(`_redo1`). 위 표에 넣지 않았다.",
                  "- dfixed(`main2fx`) 30회차는 모두 OneDrive 앱이 떠 있었다(금지 목록에 걸려 회차 전 기록만 하고 진행, prereg-v2 4절).", ""]
    valid = data[(data["verdict"] == "valid") & data["host_sd_ms"].notna()]
    pairs = paired(valid[valid["set"] == "main2"], "OneDrive 앱", "없음")
    lines += ["## 2. main2: 같은 조건끼리 OneDrive 앱 있던 회차 평균 − 없던 회차 평균(유효 회차)", "",
              f"두 무리가 모두 있는 조건 {len(pairs)}개(없음 = OneDrive 계열이 없던 11/9 저녁 호출과 05:16 전 회차). 값은 조건별 차의 중앙값(범위). "
              "무리는 시간대와 겹친다.", ""]
    lines += table(["지표", "차 중앙값", "범위", "앱 있던 쪽이 큰 조건 수"],
                   [[m, float(pairs[f"d_{m}"].median()), f"{pairs[f'd_{m}'].min():.3f} ~ {pairs[f'd_{m}'].max():.3f}", int((pairs[f"d_{m}"] > 0).sum())]
                    for m in METRICS])
    sync = paired(valid[valid["set"] == "main2"], "Sync.Service", "없음")
    lines += ["참고(앞 확인, `background.md`): Sync.Service 있던 회차 − 없던 회차, 조건 " + str(len(sync)) + "개: "
              + ", ".join(f"{m} {sync[f'd_{m}'].median():.3f}" for m in METRICS) + ".", ""]
    # dfixed: 안에 OneDrive 없는 회차가 없다. 같은 환경(pilot_c: HIGH·코어 분리·호스트 고정 프레임)의 시험 측정 (ㄷ)과 같은 조건끼리 참고로 둔다.
    rows = []
    for fps in (60, 45, 30):
        pilot_id = "A_mbase_a01" if fps == 60 else f"D_h{fps}_rtt100"
        pilot_dir = RUNS / f"s12pc_{pilot_id}_r1"
        fx = valid[(valid["set"] == "main2fx") & (valid["condition_id"] == f"DF_h{fps}_rtt100")]
        if not pilot_dir.exists() or fx.empty:
            continue
        ref = stats_row(pilot_dir)
        rows.append([f"D_h{fps}_rtt100", len(fx), *[f"{fx[m].mean():.3f} / {ref[m]:.3f}" for m in METRICS]])
    lines += ["## 3. dfixed(모두 OneDrive 앱 있음) 대 시험 측정 (ㄷ)(OneDrive 없음, 같은 환경·같은 조건, 11/9 20:14–20:22, 회차 1개)", "",
              "칸: dfixed 5회차 평균 / (ㄷ) 1회차. (ㄷ) 때는 Adobe 보조 프로세스 3개가 떠 있었다(`results/env_pilot/`). 참고값이다.", ""]
    lines += table(["조건", "dfixed 회차", *METRICS], rows)
    if EVENTLOG.exists():
        events = [line for line in EVENTLOG.read_text(encoding="utf-8").splitlines()[1:] if line.strip()]
        keep = [line for line in events if "Windows Error Reporting" not in line]
        wer = len(events) - len(keep)
        lines += ["## 4. Windows 이벤트 로그 05:10–05:20(시스템·응용 프로그램)", "",
                  f"원문 발췌 `{EVENTLOG.relative_to(REPO).as_posix()}`({len(events)}줄). Windows Error Reporting 1001(“Fault bucket , type 0”) {wer}줄은 "
                  "05:10:59–05:11:12에 몰려 있어 빼고 적는다. OneDrive 설치·업데이트(MsiInstaller, OneDrive 공급자) 이벤트는 없다.", "",
                  "```", *keep, "```", ""]
    return lines


def large_rows(set_name: str, run_id: str, per_run: pd.DataFrame) -> dict:
    run_dir = RUNS / run_id
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    frame = pd.read_csv(run_dir / "host_frame.csv")
    trial = frame[frame["trial_phase"] == "trial"]
    frames, t0 = set(trial["frame"]), trial["qpc_s"].iloc[0]
    judge = pd.read_csv(run_dir / "host_srv_judge.csv")
    judge = judge[judge["frame"].isin(frames)]
    big = judge[judge["large_correction"] == 1]
    send = pd.read_csv(run_dir / "host_srv_send.csv")
    send = send[send["frame"].isin(frames)]
    corr = send[send["result"].isin(["corr_sent", "corr_dropped"])]
    client = pd.read_csv(run_dir / "client_frame.csv")
    client = client[client["trial_phase"] == "trial"]
    item = per_run.set_index("run_id").loc[run_id]
    # 큰 보정 판정 직전 1초 안의 가장 긴 호스트·클라이언트 프레임(멈춤과 겹치는지)
    near_host = [trial[(trial["qpc_s"] > q - 1.0) & (trial["qpc_s"] <= q)]["real_delta_s"].max() * 1e3 for q in big["qpc_s"]]
    near_client = [client[(client["qpc_s"] > q - 1.0) & (client["qpc_s"] <= q)]["real_delta_s"].max() * 1e3 for q in big["qpc_s"]]
    return {"set": set_name, "run_id": run_id, "condition_id": item["condition_id"], "started_at": manifest["started_at"][:19].replace("T", " "),
            "corr_large": int(item["corr_large"]), "sent_large": int(((corr["result"] == "corr_sent") & (corr["large_correction"] == 1)).sum()),
            "judged_large": len(big), "judged_large_mode_mismatch": int(big["mode_mismatch"].sum()) if len(big) else 0,
            "large_cm_median": float(big["loc_diff_cm"].median()) if len(big) else np.nan,
            "large_cm_max": float(big["loc_diff_cm"].max()) if len(big) else np.nan,
            "error_max_cm": float(judge["loc_diff_cm"].max()), "corr_sent": int(item["corr_sent"]),
            "first_large_s": float(big["qpc_s"].min() - t0) if len(big) else np.nan, "last_large_s": float(big["qpc_s"].max() - t0) if len(big) else np.nan,
            "host_max_ms": float(trial["real_delta_s"].iloc[1:].max() * 1e3), "client_max_ms": float(client["real_delta_s"].iloc[1:].max() * 1e3),
            "host_max_at_s": float(trial["qpc_s"].loc[trial["real_delta_s"].iloc[1:].idxmax()] - t0),
            "near_host_max_ms": float(np.nanmax(near_host)) if near_host else np.nan,
            "near_client_max_ms": float(np.nanmax(near_client)) if near_client else np.nan,
            "rtt_ms": float(item["rtt_ms"])}


def large_lines() -> tuple[pd.DataFrame, list[str]]:
    per_run = {name: pd.read_csv(REPO / "results" / name / "per_run.csv") for name in ("main", "main2")}
    per_run = {name: frame[frame["kind"] == "measure"] for name, frame in per_run.items()}
    picks = []
    for name, frame in per_run.items():
        picks += [(name, run) for run in frame.loc[frame["corr_large"] > 0, "run_id"]]
        picks.append((name, f"{name}_B_rtt400_r5"))
    picks = list(dict.fromkeys(picks))
    data = pd.DataFrame([large_rows(name, run, per_run[name]) for name, run in picks])
    lines = ["# 큰 보정(15 cm 초과)과 H1 ②에서 빠진 조건(판정 아님)", "",
             "[확인] 판정에서 위치 오차가 허용 기준을 넘고 그 크기가 `NetworkLargeClientCorrectionDistance`(기본 15 cm, `CharacterMovementComponent.cpp:694`)를 "
             "넘으면 `bNetworkLargeClientCorrection`이 켜진다(`:10310`). 이동 모드가 다를 때도 켜진다(`:10302`). 켜지면 보정 전송 간격 임계가 "
             "min(0.05, 0.1) = 0.05 s가 된다(`:10809-10811`). 그래서 등록 기준 H1 ②(H1-2, 설정 간격 이하 전송 0건)는 `corr_large > 0`인 조건을 뺀다"
             "(`docs/criteria.yaml:29`, `:70`).", "",
             "칸: `corr_large` = 시행 구간 `srv_send`의 `corr_sent`·`corr_dropped` 중 큰 보정 칸 행 수(판정과 같은 정의, `analysis/h1.py:60`). "
             "보낸 큰 보정 = 그중 `corr_sent`. 판정 수 = `srv_judge`에서 큰 보정이 켜진 NewMove 판정 수, 크기 = 그 판정의 `loc_diff_cm`. "
             "시각은 시행 시작부터 초. 직전 1초 최대 프레임 = 큰 보정 판정마다 그 앞 1초 안의 가장 긴 프레임 간격(멈춤과 겹치는지).", ""]
    excluded = {name: sorted(frame.loc[frame["corr_large"] > 0, "condition_id"].unique()) for name, frame in per_run.items()}
    lines += ["## 1. H1 ②(H1-2)에서 빠진 조건", "", *table(["세트", "빠진 조건(corr_large > 0)", "조건 수"],
                                                        [[name, ", ".join(conds), len(conds)] for name, conds in excluded.items()])]
    rows = [[r.set, r.run_id, r.started_at, r.corr_large, r.sent_large, r.judged_large, r.judged_large_mode_mismatch,
             f"{r.large_cm_median:.2f}" if not np.isnan(r.large_cm_median) else "-", f"{r.large_cm_max:.2f}" if not np.isnan(r.large_cm_max) else "-",
             f"{r.error_max_cm:.2f}", f"{r.first_large_s:.1f}–{r.last_large_s:.1f}" if not np.isnan(r.first_large_s) else "-",
             f"{r.host_max_ms:.1f} (+{r.host_max_at_s:.1f} s)", f"{r.client_max_ms:.1f}",
             f"{r.near_host_max_ms:.1f} / {r.near_client_max_ms:.1f}" if not np.isnan(r.near_host_max_ms) else "-", f"{r.rtt_ms:.1f}"]
            for r in data.itertuples()]
    lines += ["## 2. 회차별(main은 큰 보정이 있던 회차 전부, main2도 전부, 두 세트의 `B_rtt400_r5`는 0이어도 넣음)", "",
              *table(["세트", "회차", "시작", "corr_large", "보낸 큰 보정", "큰 보정 판정", "그중 모드 불일치", "크기 중앙값 cm", "크기 최대 cm",
                      "모든 판정 오차 최대 cm", "큰 보정 시각 s", "호스트 최대 프레임 ms(시각)", "클라 최대 프레임 ms", "직전 1초 최대 프레임 호스트/클라 ms",
                      "실측 왕복 ms"], rows)]
    by_condition = data[data["corr_large"] > 0].groupby(["set", "condition_id"]).agg(
        runs=("run_id", "size"), corr_large=("corr_large", "sum"), judged=("judged_large", "sum"), cm_max=("large_cm_max", "max")).reset_index()
    lines += ["## 3. 조건별(큰 보정이 있던 조건)", "", *table(["세트", "조건", "큰 보정 회차 수(5 중)", "corr_large 합", "큰 보정 판정 합", "크기 최대 cm"],
                                                          by_condition.values.tolist())]
    return data, lines


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    (REPO / "results" / "main2_run" / "onedrive_app.md").write_text("\n".join(onedrive_lines()), encoding="utf-8")
    data, lines = large_lines()
    data.to_csv(REPO / "results" / "main2" / "large_corrections.csv", index=False, encoding="utf-8")
    (REPO / "results" / "main2" / "large_corrections.md").write_text("\n".join(lines), encoding="utf-8")
    print("→ results/main2_run/onedrive_app.md, results/main2/large_corrections.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
