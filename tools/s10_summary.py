"""본 측정(또는 시험 실행)의 실행 기록을 요약한다(S10). 가설 지표와 판정은 내지 않는다(S11). 원자료는 읽기만 한다.
--backup이면 Runs/<prefix>_*를 그 폴더 아래 <prefix>_<날짜>로 복사하고 폴더별 해시를 대조한다."""
import argparse
import csv
import datetime
import hashlib
import json
import math
import shutil
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

import pandas as pd  # noqa: E402

import check_env  # noqa: E402
import run_conditions as rc  # noqa: E402
import run_stats  # noqa: E402
from analysis import common, load  # noqa: E402
from s8_tables import CLUSTER_GAP_MS  # noqa: E402  같은 무리 규칙(같은 설정 왕복 안 최솟값보다 8 ms 넘게 크면 높은 무리)

RUNS = REPO / "Runs"
SLOW_START_S = 150   # 회차 시작 간격이 이보다 길면 이상 사건으로 적는다(정상 약 92초)
RTT_OUTLIER_MS = 20  # 같은 무리 중앙값에서 이만큼 넘게 떨어진 회차를 적는다


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def _num(value, digits: int = 1) -> str:
    return "" if value is None or (isinstance(value, float) and math.isnan(value)) else f"{value:.{digits}f}"


def mapping(plan: dict, prefix: str) -> dict:
    """plan.json의 순서를 조건표로 다시 만들어 회차 → 조건을 얻는다. 순서가 다르면 멈춘다."""
    doc, decisions, _ = rc.load_set(plan["set"])
    runs = rc.build_plan(rc.expand(doc, decisions), prefix, plan["seed"], plan["shuffle"], plan["reps"])
    if [run.run_id for run in runs] != plan["order"]:
        raise SystemExit("plan.json의 순서가 조건표와 다르다")
    return {run.run_id: run for run in runs}


def _log_lines(run_dir: Path) -> int:
    try:
        return sum(len(run_stats.log_lines_in_trial(run_dir, role)) for role in ("host", "client"))
    except (StopIteration, FileNotFoundError):
        return -1


def run_table(runs: list) -> pd.DataFrame:
    rows = []
    for run in runs:
        frames, manifest = common.frames(run), run.manifest
        mismatched = [item.name for item, _, _, verdict in check_env.check(run.dir) if verdict in ("X", check_env.NOT_FOUND)]
        rows.append({"run_id": run.id, "condition_id": manifest.get("condition_id"), "block": manifest.get("block"),
                     "rep": manifest.get("rep"), "attempt": manifest.get("attempt"), "started_at": manifest.get("started_at"),
                     "set_rtt_ms": run.args["rtt_ms"], "set_loss_pct": run.args["loss_pct"], "set_host_fps": run.args["host_fps"],
                     "predict": manifest.get("predict"), **common.rtt(run), "fg_left_ratio": common.foreground(run)["fg_left_ratio"],
                     **{key: frames[key] for key in ("host_fps", "client_fps", "host_frame_max_ms", "host_over_25ms", "host_over_50ms",
                                                     "client_over_25ms")},
                     "log_lines_in_trial": _log_lines(run.dir), "env_mismatch": ";".join(mismatched), "qos_ok": rc.qos_ok(manifest),
                     "dll_sha12": ((manifest.get("project_dll") or {}).get("sha256") or "")[:12],
                     "git_commit": ((manifest.get("git") or {}).get("commit") or "")[:7]})
    return pd.DataFrame(rows)


def clusters(table: pd.DataFrame) -> pd.DataFrame:
    """S8과 같은 규칙. 같은 (설정 왕복, 호스트 fps) 안 최솟값보다 CLUSTER_GAP_MS 넘게 크면 높은 무리(약 한 프레임 큰 회차)."""
    data = table.copy()
    data["low_rtt"] = data.groupby(["set_rtt_ms", "set_host_fps"])["rtt_ms"].transform("min")
    data["high"] = data["rtt_ms"] - data["low_rtt"] > CLUSTER_GAP_MS
    return data


def execution_lines(plan: dict, rows: list[dict], invocations: list[dict]) -> list[str]:
    starts = [datetime.datetime.fromisoformat(row["started_at"]) for row in rows]
    ends = [start + datetime.timedelta(seconds=float(row["elapsed_s"])) for start, row in zip(starts, rows)]
    lines = ["## 1. 실행", "",
             f"- 세트 {plan['set']}{'(시험)' if plan.get('trial') else ''}, 시드 {plan['seed']}, 섞기 `{plan['shuffle']}`, 계획 만든 때 {plan.get('created_at', '')}"]
    if starts:
        lines.append(f"- 기간 {min(starts):%Y-%m-%d %H:%M:%S} ~ {max(ends):%Y-%m-%d %H:%M:%S}"
                     f"({(max(ends) - min(starts)).total_seconds() / 3600:.2f}시간), 시도 {len(rows)}, 실행기 호출 {len(invocations)}번")
    lines += [f"- 호출 {row['invocation']} ~ {row['ended_at']}: 시도 {row['attempts']}, 끝난 뒤 유효 {row['valid']}/{row['planned']}, "
              f"멈춘 이유 {row['stop_reason'] or '없음'}, 종료 코드 {row['exit_code']}" for row in invocations]
    return lines + [""]


def build_lines(plan: dict, table: pd.DataFrame) -> list[str]:
    return ["## 2. 빌드 식별값", "",
            f"- DLL `{plan['dll_sha256']}`(유효 회차의 DLL {table['dll_sha12'].nunique()}종), 커밋 `{plan.get('git_commit', '')}`"
            f"(유효 회차 {sorted(table['git_commit'].unique())})",
            "- 조건 파일 sha256 " + ", ".join(f"`{name}` `{digest[:16]}`" for name, digest in plan["conditions_sha256"].items())
            + f", 기준 `docs/criteria.yaml` `{(plan.get('criteria_sha256') or '')[:16]}`",
            f"- 표 4 전력 조절 해제 확인 {int(table['qos_ok'].sum())}/{len(table)}, check_env 불일치 회차 {int((table['env_mismatch'] != '').sum())}, "
            f"시행 중 로그 줄이 있는 회차 {int((table['log_lines_in_trial'] != 0).sum())}",
            f"- 사전 점검 {plan.get('precheck') or '기록 없음'}", ""]


def count_lines(ids: list[str], rows: list[dict], last: dict) -> list[str]:
    flagged = [row for row in rows if row["verdict"] == "rerun"]
    kinds = Counter(reason.split(" ", 1)[0].rstrip(":") for row in flagged for reason in row["reasons"].split(" / ") if reason)
    human = [row for row in last.values() if row["requeue"].startswith("사람 확인")]
    valid = [name for name in ids if name in last and last[name]["verdict"] == "valid"]
    lines = ["## 3. 회차 수", "",
             f"- 계획 {len(ids)}, 유효 {len(valid)}, 시도 {len(rows)}, 다시 측정된 시도 {len(flagged)}"
             + (f"({', '.join(f'{name} {count}' for name, count in sorted(kinds.items()))})" if kinds else "")
             + f", 실행 실패 시도 {sum(row['result'] != 'ok' for row in rows)}, 사람 확인 {len(human)}, 안 돎 {sum(name not in last for name in ids)}", ""]
    if flagged:
        lines += ["| 순번 | 회차 | 시도 | 시작 | 사유 | 옮긴 폴더 | 처리 |", "|---|---|---|---|---|---|---|"]
        lines += [f"| {row['seq']} | `{row['run_id']}` | {row['attempt']} | {row['started_at']} | {row['reasons']} | {row['moved_to'] or '-'} | "
                  f"{row['requeue']} |" for row in flagged] + [""]
    return lines


def condition_lines(ids: list[str], runs_by_id: dict, rows: list[dict], last: dict) -> list[str]:
    by_condition: dict[str, list[str]] = {}
    for name in ids:
        by_condition.setdefault(runs_by_id[name].condition.id, []).append(name)
    lines = ["## 4. 조건별 유효 회차", "", "| 조건 | 블록 | 유효 | 계획 | 시도 | 다시 측정된 회차 |", "|---|---|---|---|---|---|"]
    for cid, names in by_condition.items():
        attempts = [row for row in rows if row["run_id"] in names]
        redo = sorted({row["run_id"].rsplit("_", 1)[-1] for row in attempts if row["verdict"] == "rerun"})
        valid = sum((last.get(name) or {}).get("verdict") == "valid" for name in names)
        lines.append(f"| `{cid}` | {','.join(runs_by_id[names[0]].condition.blocks)} | {valid} | {len(names)} | {len(attempts)} | {' '.join(redo) or '-'} |")
    return lines + [""]


def rtt_lines(table: pd.DataFrame) -> list[str]:
    data = clusters(table)
    lines = ["## 5. 실측 왕복 지연", "",
             "왕복이다. 회차별 값은 클라이언트 `ExactPing`의 시행 구간 중앙값(`analysis.common.rtt`, S11 분석의 x축과 같은 값)이다. "
             "설정 왕복 R은 서버·클라이언트에 편도 R/2씩 걸었다. "
             f"높은 무리 = 같은 (설정 왕복, 호스트 fps) 안 최솟값보다 {CLUSTER_GAP_MS:g} ms 넘게 큰 회차(`tools/s8_tables.py`와 같은 규칙, 약 한 프레임 큰 회차).", "",
             "| 설정 왕복 ms | 호스트 fps | 회차 | 중앙 ms | 최소~최대 ms | 높은 무리 | 비율 | 낮은 무리 중앙 ms | 높은 무리 중앙 ms | 차 ms |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for (rtt, fps), part in data.groupby(["set_rtt_ms", "set_host_fps"]):
        high, low = part[part["high"]], part[~part["high"]]
        gap = high["rtt_ms"].median() - low["rtt_ms"].median() if len(high) else math.nan
        lines.append(f"| {rtt:g} | {fps:g} | {len(part)} | {part['rtt_ms'].median():.1f} | {part['rtt_ms'].min():.1f}~{part['rtt_ms'].max():.1f} | "
                     f"{len(high)} | {len(high) / len(part):.0%} | {_num(low['rtt_ms'].median())} | {_num(high['rtt_ms'].median())} | {_num(gap)} |")
    base = data[data["set_host_fps"] == 60]
    if len(base):
        lines += ["", f"호스트·클라이언트 60 fps 회차 {len(base)}개 중 높은 무리 {int(base['high'].sum())}개({base['high'].mean():.1%})."]
    return lines + [""]


def event_lines(table: pd.DataFrame, rows: list[dict], invocations: list[dict]) -> list[str]:
    data, found = clusters(table), []
    for row in data.to_dict("records"):
        if row["fg_left_ratio"] > 0:
            found.append(f"`{row['run_id']}` 시행 중 클라이언트가 아닌 앞 창 표본 {row['fg_left_ratio']:.1%}(다시 측정 기준 10% 이하)")
        column = "host_over_50ms" if row["set_host_fps"] == 30 else "host_over_25ms"
        if row[column] > 0:
            found.append(f"`{row['run_id']}` 호스트 {row['set_host_fps']} fps 기준 초과 프레임 {row[column]}개(다시 측정 기준 3개 이하)")
        if row["client_over_25ms"] > 0:
            found.append(f"`{row['run_id']}` 클라이언트 25 ms 초과 프레임 {row['client_over_25ms']}개(기록만)")
        if row["log_lines_in_trial"] != 0:
            found.append(f"`{row['run_id']}` 시행 중 로그 줄 {row['log_lines_in_trial']}(-1은 표시 줄 없음)")
        if row["env_mismatch"]:
            found.append(f"`{row['run_id']}` check_env 불일치: {row['env_mismatch']}")
    middle = data.groupby(["set_rtt_ms", "set_host_fps", "high"])["rtt_ms"].transform("median")
    found += [f"`{name}` 실측 왕복 {value:.1f} ms가 같은 무리 중앙값에서 {abs(value - centre):.1f} ms 떨어짐"
              for name, value, centre in zip(data["run_id"], data["rtt_ms"], middle) if abs(value - centre) > RTT_OUTLIER_MS]
    found += [f"`{row['run_id']}` 시도 {row['attempt']}: {row['note']}" for row in rows if row["note"]]
    starts = sorted(datetime.datetime.fromisoformat(row["started_at"]) for row in rows)
    found += [f"{a:%m-%d %H:%M:%S} → {b:%H:%M:%S} 회차 시작 간격 {(b - a).total_seconds():.0f}초"
              for a, b in zip(starts, starts[1:]) if (b - a).total_seconds() > SLOW_START_S]
    found += [f"실행기 호출 {row['invocation']}이 멈춤: {row['stop_reason']}" for row in invocations if row["stop_reason"]]
    return ["## 6. 이상 사건", ""] + ([f"- {text}" for text in found] or ["없음."]) + [""]


def folder_digest(path: Path) -> dict:
    digest, files, size = hashlib.sha256(), 0, 0
    for item in sorted(entry for entry in path.rglob("*") if entry.is_file()):
        data = item.read_bytes()
        digest.update(f"{item.relative_to(path).as_posix()}\0{hashlib.sha256(data).hexdigest()}\n".encode("utf-8"))
        files, size = files + 1, size + len(data)
    return {"files": files, "bytes": size, "sha256": digest.hexdigest()}


def raw_hashes(root: Path, prefix: str) -> list[dict]:
    rows = []
    for path in sorted(root.glob(f"{prefix}_*")):
        if path.name.endswith((".tmp", "_STOP")):
            continue
        if path.is_dir():
            rows.append({"name": path.name, **folder_digest(path)})
        else:
            data = path.read_bytes()
            rows.append({"name": path.name, "files": 1, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    return rows


def backup(root: Path, prefix: str, dest: Path, expected: list[dict]) -> list[str]:
    target = dest / f"{prefix}_{datetime.date.today():%Y%m%d}"
    if target.exists():
        raise SystemExit(f"{target}가 이미 있다")
    target.mkdir(parents=True)
    for row in expected:
        source = root / row["name"]
        (shutil.copytree if source.is_dir() else shutil.copy2)(source, target / row["name"])
    copied = {row["name"]: row for row in raw_hashes(target, prefix)}
    bad = [row["name"] for row in expected if copied.get(row["name"]) != row]
    total = sum(row["bytes"] for row in expected) / 2**20
    return ["## 8. 백업", "", f"- `{target}`: {len(copied)}개, {total:.0f} MB, 해시가 다른 것 {len(bad)}" + (f": {bad}" if bad else ""), ""]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--backup", type=Path, help="원자료를 복사할 폴더. 그 아래 <prefix>_<날짜>를 만든다")
    args = parser.parse_args()
    plan = json.loads((RUNS / f"{args.prefix}_plan.json").read_text(encoding="utf-8"))
    ids = plan.get("selected") or plan["order"]
    rows = [row for row in rc.read_progress(RUNS / f"{args.prefix}_progress.csv") if row["run_id"] in set(ids)]
    invocations = read_csv(RUNS / f"{args.prefix}_invocations.csv")
    last = {row["run_id"]: row for row in rows}
    runs_by_id = mapping(plan, args.prefix)
    valid = [load.Run(RUNS / name) for name in ids if (last.get(name) or {}).get("verdict") == "valid" and (RUNS / name / "manifest.json").exists()]
    table = run_table(valid)
    hashes = raw_hashes(RUNS, args.prefix)
    lines = [f"# 실행 기록 요약 `{args.prefix}`", "", "`tools/s10_summary.py`가 원자료를 읽기만 해서 냈다. 가설 지표와 판정은 없다(S11).", ""]
    lines += execution_lines(plan, rows, invocations)
    lines += build_lines(plan, table) if not table.empty else ["## 2. 빌드 식별값", "", "유효 회차가 없다.", ""]
    lines += count_lines(ids, rows, last) + condition_lines(ids, runs_by_id, rows, last)
    if not table.empty:
        lines += rtt_lines(table) + event_lines(table, rows, invocations)
    lines += ["## 7. 원자료", "", f"- `Runs/{args.prefix}_*` {len(hashes)}개, {sum(row['bytes'] for row in hashes) / 2**20:.0f} MB. "
              "폴더별 해시는 `raw_hashes.csv`(커밋한다). 원자료는 커밋하지 않는다", ""]
    if args.backup:
        lines += backup(RUNS, args.prefix, args.backup, hashes)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    table.to_csv(args.out / "runs.csv", index=False, encoding="utf-8")
    pd.DataFrame(rows, columns=rc.PROGRESS_COLUMNS).to_csv(args.out / "attempts.csv", index=False, encoding="utf-8")
    pd.DataFrame(hashes).to_csv(args.out / "raw_hashes.csv", index=False, encoding="utf-8")
    for name in ("plan.json", "invocations.csv", "precheck.md", "summary.txt"):
        if (source := RUNS / f"{args.prefix}_{name}").exists():
            shutil.copy2(source, args.out / source.name)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
