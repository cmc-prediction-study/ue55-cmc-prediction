"""조건 표(conditions/*.yaml)를 읽어 회차를 섞은 순서로 무인 실행한다. 한 회차는 launch.run_pair가 돌린다.
회차가 끝나면 다시 측정 규칙(docs/criteria.yaml rerun_rules)과 실행 환경을 바로 보고, 걸린 회차는 폴더를 옮겨 남긴 뒤 순서 끝에 다시 넣는다."""
import argparse
import contextlib
import csv
import ctypes
import dataclasses
import datetime
import hashlib
import io
import itertools
import json
import math
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

try:
    import pandas as pd
    import yaml
except ModuleNotFoundError:
    sys.exit("PyYAML 또는 pandas가 없다. .venv/Scripts/python tools/run_conditions.py로 실행한다")

import check_env  # tools/ 안의 모듈. 실행기는 tools/에서 돈다
from cmclab import envcheck, envstats, placement
from cmclab.launch import (CODE_PATHS, PROJECT_DLL, REPO, RUNS, LaunchConfig, LaunchError, _is_check, build_commands,
                           check_dll_fresh, run_pair)
from cmclab.procs import describe, engine_processes

sys.path.insert(0, str(REPO))
from analysis import common as acommon  # noqa: E402
from analysis import criteria as acriteria  # noqa: E402
from analysis import load as aload  # noqa: E402

CONDITIONS = REPO / "conditions"
CRITERIA = REPO / "docs" / "criteria.yaml"
# S12: 비교 세트는 등록 폴더(conditions/) 밖에 둔다. 결정 사항 값은 계속 conditions/decisions.yaml에서 읽는다.
SET_FILES = {"prelim": CONDITIONS / "prelim.yaml", "main": CONDITIONS / "main.yaml",
             "dfixed": REPO / "conditions_cmp" / "dfixed.yaml"}
ENVS = REPO / "envs"
ENV_KEYS = {"name", "extends", "note", "priority", "affinity", "core_limit", "fixed_frame", "checks"}
CHECK_KEYS = {"ac_power", "power_scheme", "power_overlay", "game_mode", "fixed_share_max", "fixed_share_min", "stop", "warn"}
# 실행기가 고칠 수 없어 바로 멈추는 배치 문제(계획 변경 1-2). 시행 중 스레드 이탈은 다시 걸었으니 다시 측정 사유만(변경 3).
PLACEMENT_STOPS = ("_priority_", "_affinity_", "_not_resumed", "_threads_outside=", "_cores=", "placement_failed")
ENV_COLUMNS = ["run_id", "attempt", "verdict"] + [f"{role}_{key}" for role in ("host", "client") for key in
               ("real_sd_ms", "real_p99_ms", "real_max_ms", "world_sd_ms", "fixed_share", "drift_ms", "offset_spread_ms")] + [
               "exact_ping_client_ms", "path_median_ms", "up_median_ms", "down_median_ms", "path_pairs", "moves_0", "moves_2plus",
               "forbidden_before", "forbidden_new", "warn"]
# 실행기는 다시 측정 판정에 analysis/와 등록 기준을 쓴다. 측정 도중 바뀌면 안 되는 경로다.
RUNNER_PATHS = (*CODE_PATHS, "analysis", "docs/criteria.yaml")
PLACEHOLDER = "TBD_"
REFERENCE = re.compile(r"\$(\w+)")
LABEL_FIELDS = ("predict",)
OVERHEAD_S = 25          # S4 실측. 예비 60초 시행 16회차 85.4~86.2초(S10 계획 4.5절)
CHECK_S = 2              # 회차 사이 프로세스 조회, git·DLL 확인, 다시 측정 검사
IDLE_WAIT_S = 600        # 다른 세션의 빌드가 끝나기를 기다리는 상한
CONFLICT_WAITS = 3       # 폴더를 만들기 전 conflict 거부를 기다렸다 다시 부르는 횟수
RETIRE_TRIES = 5
STARTUP_S = 18           # 시작부터 접속 완료까지(예비 17.4~18.5초). 상태 파일의 '시행 끝 예상'에만 쓴다
QOS_EXPECTED = {"set": True, "control_mask": 5, "state_mask": 0}  # 표 4 프로세스 조건(docs/env/S1_environment.md)
SYSTEM_DRIVE = Path(os.environ.get("SystemDrive", "C:") + "\\")
ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002  # winbase.h
LIMIT_FIELDS = ("max_consecutive_fails", "max_replacements_per_run", "max_replacements_per_condition", "max_replacements",
                "min_free_gb", "min_system_free_gb", "gap_seconds")
PROGRESS_COLUMNS = ["seq", "invocation", "order", "run_id", "group", "condition_id", "rep", "attempt", "started_at", "elapsed_s",
                    "result", "problems", "verdict", "reasons", "connect_fail", "moved_to", "requeue",
                    "fg_left_ratio", "host_over_25ms", "host_over_50ms", "qos_ok", "env_ok", "rtt_client_ms",
                    "host_code", "client_code", "kind", "fg_samples", "fg_client_samples", "git_commit", "git_dirty", "dll_sha12", "note"]
INVOCATION_COLUMNS = ["invocation", "ended_at", "attempts", "valid", "planned", "stop_reason", "exit_code"]


def _config_fields() -> set[str]:
    return {item.name for item in dataclasses.fields(LaunchConfig)}


@dataclass
class Condition:
    id: str
    groups: list[str]
    blocks: list[str]
    reps: int
    fields: dict
    labels: dict
    aliases: list[str] = field(default_factory=list)


@dataclass
class PlannedRun:
    run_id: str
    condition: Condition
    rep: int
    order: int = 0
    env: dict = field(default_factory=dict)   # S12 실행 환경(env_launch). 조건 값이 아니라 is_done 비교에 넣지 않는다

    def config(self) -> LaunchConfig:
        return LaunchConfig(run_id=self.run_id, **(self.condition.fields | self.env))


@dataclass
class Verdict:
    """한 시도의 판정. status는 valid(유효 회차), rerun(폴더를 옮기고 다시 넣을 회차), refused(폴더를 만들기 전 거부).
    stop이 있으면 묶음을 멈춘다."""
    status: str
    reasons: list[str] = field(default_factory=list)
    connect_fail: bool = False
    values: dict = field(default_factory=dict)
    stop: str = ""


@dataclass
class Tally:
    """이번 실행(호출)의 다시 넣기 수와 연속 사유. 이어 하기는 사람이 원인을 본 뒤라 새로 센다."""
    per_run: dict = field(default_factory=dict)
    per_condition: dict = field(default_factory=dict)
    total: int = 0
    streak: list = field(default_factory=list)   # 연속으로 다시 측정 사유가 난 시도마다 접속 실패 여부


@dataclass
class Context:
    prefix: str
    invocation: str
    rules: list
    queue: list
    tally: Tally = field(default_factory=Tally)
    seq: int = 1
    env: dict = field(default_factory=dict)       # 실행 환경 프로필(전개한 것). 없으면 S10과 같다
    lists: dict = field(default_factory=dict)     # envs/processes.yaml
    before: dict | None = None                    # 직전 회차 시작 전 PC 상태

    @property
    def progress(self) -> Path:
        return RUNS / f"{self.prefix}_progress.csv"

    @property
    def status(self) -> Path:
        return RUNS / f"{self.prefix}_status.md"

    @property
    def stop_file(self) -> Path:
        return RUNS / f"{self.prefix}_STOP"


def resolve(value, names: dict):
    if isinstance(value, dict):
        return {key: resolve(item, names) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve(item, names) for item in value]
    if isinstance(value, str) and (match := REFERENCE.fullmatch(value)):
        if match[1] not in names:
            raise SystemExit(f"정의되지 않은 변수: {value}")
        return names[match[1]]
    if isinstance(value, str) and "$" in value:
        raise SystemExit(f"변수는 값 전체로만 쓴다: {value}")
    return value


def _token(value) -> str:
    return f"{value:g}" if isinstance(value, (int, float)) else str(value)


def _levels(name: str, spec) -> list[tuple[str, dict]]:
    """사전이면 (수준 이름, 덮어쓸 값), 목록이면 (값, {요인 이름: 값})."""
    if isinstance(spec, dict):
        return [(str(level), over or {}) for level, over in spec.items()]
    return [(_token(value), {name: value}) for value in spec]


def _flatten_inject(values: dict) -> dict:
    inject = values.pop("inject", {})
    return values | inject


def names_of(doc: dict, decisions: dict) -> dict:
    return decisions | (doc.get("vars") or {})


def expand(doc: dict, decisions: dict) -> list[Condition]:
    names = names_of(doc, decisions)
    common = resolve(doc["common"], names)
    known = _config_fields() | set(LABEL_FIELDS)
    out = []
    for group_name, raw in doc["groups"].items():
        group = resolve(raw, names)
        factors = group.get("factors") or {}
        axes = [_levels(name, spec) for name, spec in factors.items()]
        for combo in itertools.product(*axes):
            values = _flatten_inject(common | (group.get("base") or {}))
            for _, over in combo:
                values = _flatten_inject(values | over)
            if unknown := set(values) - known:
                raise SystemExit(f"{group_name}: 모르는 값 {sorted(unknown)}")
            level_names = dict(zip(factors, (level for level, _ in combo)))
            labels = {key: values.pop(key) for key in LABEL_FIELDS if key in values}
            out.append(Condition(group["id"].format(**level_names), [group_name], list(group.get("blocks") or []),
                                 resolve(group.get("reps", doc.get("reps", 1)), names), values, labels))
    return merge_same(out) if doc.get("merge") else out


def merge_same(conditions: list[Condition]) -> list[Condition]:
    """실행 값과 라벨이 같은 조건을 먼저 나온 것 하나로 묶는다. 뒤의 이름은 aliases에, 블록 태그는 합쳐 둔다."""
    merged: dict[str, Condition] = {}
    for item in conditions:
        key = json.dumps([item.fields, item.labels], sort_keys=True)
        if key not in merged:
            merged[key] = item
            continue
        first = merged[key]
        if first.reps != item.reps:
            raise SystemExit(f"{first.id}, {item.id}: 값이 같은데 반복 수가 다르다")
        first.aliases.append(item.id)
        first.groups += [name for name in item.groups if name not in first.groups]
        first.blocks += [name for name in item.blocks if name not in first.blocks]
    return list(merged.values())


def _not_buildable(run: PlannedRun) -> str:
    """LaunchConfig에 넣을 수 없는 자리표시 값. 이유 문자열, 괜찮으면 빈 문자열."""
    for key, value in run.condition.fields.items():
        if isinstance(value, str) and value.startswith(PLACEHOLDER):
            return f"{key}={value}"
    return ""


def unready(run: PlannedRun) -> str:
    """실행할 수 없는 이유. 자리표시 값, 없는 입력 파일."""
    if reason := _not_buildable(run):
        return reason
    path = run.condition.fields.get("input_file")
    if path and not (REPO / path).is_file():
        return f"입력 파일 없음: {path}"
    return ""


def is_check_run(run: PlannedRun) -> bool:
    """check 판정은 launch.py에 맡긴다. LaunchConfig를 못 만드는 회차는 측정 회차로 둔다."""
    return not _not_buildable(run) and _is_check(run.config())


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for key, value in over.items():
        out[key] = _merge(base[key], value) if isinstance(value, dict) and isinstance(base.get(key), dict) else value
    return out


def load_env(path: Path | None) -> dict:
    """S12 실행 환경 프로필(envs/*.yaml). 없으면 빈 사전(S10과 같다). extends는 깊게 합치고 목록은 바꿔 넣는다.
    마스크는 문자열("0x00FF00")로 적고 정수로 바꾼다."""
    if path is None:
        return {}
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if unknown := set(data) - ENV_KEYS:
        raise SystemExit(f"{Path(path).name}: 모르는 키 {sorted(unknown)}")
    if unknown := set(data.get("checks") or {}) - CHECK_KEYS:
        raise SystemExit(f"{Path(path).name}: checks에 모르는 키 {sorted(unknown)}")
    if parent := data.pop("extends", None):
        data = _merge(load_env(ENVS / f"{parent}.yaml"), data)
    if data.get("priority", "") not in ("", "normal", "high"):
        raise SystemExit(f"{Path(path).name}: priority는 '', normal, high만 받는다(REALTIME 금지)")
    data["affinity"] = {key: int(str(value), 0) for key, value in (data.get("affinity") or {}).items()}
    return data


def env_problems(env: dict, cores: dict[int, int]) -> list[str]:
    """마스크 겹침, 시스템 밖 비트, 호스트·클라이언트는 성능 코어(가장 높은 효율 등급)만, 실행기는 그 밖의 코어만."""
    masks = env.get("affinity") or {}
    system = sum(1 << bit for bit in cores)
    top = max(cores.values()) if cores else 0
    performance = sum(1 << bit for bit, level in cores.items() if level == top)
    problems = []
    for name, mask in masks.items():
        if mask & ~system:
            problems.append(f"{name} 마스크 {mask:#08x}에 없는 프로세서")
    for one, two in itertools.combinations(sorted(masks), 2):
        if masks[one] & masks[two]:
            problems.append(f"{one}·{two} 마스크가 겹친다")
    for name in ("host", "client"):
        if masks.get(name, 0) & ~performance:
            problems.append(f"{name} 마스크가 성능 코어 밖을 포함한다")
    if masks.get("runner", 0) & performance:
        problems.append("runner 마스크가 성능 코어를 포함한다")
    if env.get("checks") and not set(env["checks"].get("stop", []) + env["checks"].get("warn", [])) <= set(load_lists()):
        problems.append("checks의 목록 이름이 envs/processes.yaml에 없다")
    return problems


def env_launch(env: dict) -> dict:
    """LaunchConfig에 합칠 값. 프로필이 고정 프레임을 켜면 모든 조건에 건다((ㄷ)). 끄면 조건 값(dfixed)을 따른다."""
    if not env:
        return {}
    masks = env.get("affinity") or {}
    out = {"priority": env.get("priority", ""), "host_affinity": masks.get("host", 0),
           "client_affinity": masks.get("client", 0), "core_limit": int(env.get("core_limit", 0)), "process_snapshot": True}
    if env.get("fixed_frame"):
        out["fixed_frame"] = True
    return out


def load_lists() -> dict:
    return yaml.safe_load((ENVS / "processes.yaml").read_text(encoding="utf-8"))


def build_plan(conditions: list[Condition], prefix: str, seed: int, shuffle: str, reps: int | None,
               env_fields: dict | None = None) -> list[PlannedRun]:
    """check 회차는 맨 끝이다. 엔진 로그의 파일 쓰기가 다른 회차에 섞이지 않게 한다."""
    runs = [PlannedRun(f"{prefix}_{item.id}_r{rep}", item, rep, env=dict(env_fields or {})) for item in conditions
            for rep in range(1, (reps or item.reps) + 1)]
    names = [run.run_id for run in runs]
    if len(set(names)) != len(names):
        raise SystemExit("회차 이름이 겹친다")
    for name in names:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
            raise SystemExit(f"폴더 이름에 못 쓰는 글자: {name}")
    rng = random.Random(seed)
    measure = [run for run in runs if not is_check_run(run)]
    check = [run for run in runs if is_check_run(run)]
    if shuffle == "pass":
        ordered = []
        for rep in sorted({run.rep for run in measure}):
            batch = [run for run in measure if run.rep == rep]
            rng.shuffle(batch)
            ordered += batch
    elif shuffle == "all":
        ordered = list(measure)
        rng.shuffle(ordered)
    else:
        raise SystemExit(f"모르는 shuffle: {shuffle}")
    rng.shuffle(check)
    ordered += check
    for index, run in enumerate(ordered, 1):
        run.order = index
    return ordered


def estimate_s(runs: list[PlannedRun], gap_s: float) -> float:
    return sum(run.condition.fields.get("trial_seconds", 30) + OVERHEAD_S + CHECK_S + gap_s for run in runs)


def print_plan(runs: list[PlannedRun], doc: dict, decisions: dict, conditions: list[Condition], gap_s: float) -> None:
    common = resolve(doc["common"], names_of(doc, decisions))
    for run in runs:
        item = run.condition
        status = unready(run)
        if not _not_buildable(run):
            build_commands(run.config(), RUNS / run.run_id)  # 홀수 왕복 등을 여기서 잡는다
        show = {key: value for key, value in item.fields.items() if value != common.get(key)}
        print(f"{run.order:3d} {run.run_id:30s} {','.join(item.blocks) or '-':6s} {show}"
              + (f"  [실행 불가: {status}]" if status else ""))
    defined = len(conditions) + sum(len(item.aliases) for item in conditions)
    print(f"\n세트 {doc['set']}: 정의 {defined}, 겹쳐서 없어진 조건 {defined - len(conditions)}, 최종 조건 {len(conditions)}, "
          f"회차 {len(runs)}, check {sum(is_check_run(run) for run in runs)}, 실행 불가 {sum(bool(unready(run)) for run in runs)}")
    print("공통:", common)
    counts = {}
    for run in runs:
        counts[run.condition.groups[0]] = counts.get(run.condition.groups[0], 0) + 1
    print("묶음별 회차(겹침은 앞 묶음):", counts)
    for name, value in resolve(doc.get("premises") or {}, names_of(doc, decisions)).items():
        print(f"전제 {name}: {value}")
    for item in conditions:
        if item.aliases:
            print(f"겹침: {item.id} 태그 {','.join(item.blocks)} 별칭 {','.join(item.aliases)}")
    print(f"예상 시간: {estimate_s(runs, gap_s) / 60:.0f}분 (회차당 시행 + 오버헤드 {OVERHEAD_S}초 + 대기 {gap_s:g}초 + 조회 {CHECK_S}초, "
          "재시도 제외. 오버헤드는 왕복 100 ms 실측)")


def load_set(name: str) -> tuple[dict, dict, dict]:
    paths = {"set": SET_FILES.get(name, CONDITIONS / f"{name}.yaml"), "decisions": CONDITIONS / "decisions.yaml"}
    texts = {key: path.read_bytes() for key, path in paths.items()}
    hashes = {paths[key].name: hashlib.sha256(data).hexdigest() for key, data in texts.items()}
    return yaml.safe_load(texts["set"].decode("utf-8")), yaml.safe_load(texts["decisions"].decode("utf-8")), hashes


def check_counts(doc: dict, runs: list[PlannedRun], reps: int | None) -> None:
    if "expected_runs" in doc and reps is None and len(runs) != doc["expected_runs"]:
        raise SystemExit(f"회차 수가 {len(runs)}이다. {doc['set']}.yaml은 {doc['expected_runs']}를 기대한다")


def dirty_files() -> list[str]:
    out = subprocess.run(["git", "status", "--porcelain", "--", *RUNNER_PATHS], cwd=REPO,
                         capture_output=True, text=True, check=True).stdout
    return out.splitlines()


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=True).stdout.strip()


def free_gb(path: Path) -> float:
    return shutil.disk_usage(path).free / 2**30


def keep_awake(on: bool) -> None:
    """실행기가 도는 동안 절전과 화면 끄기를 막는다. 시스템 설정은 바꾸지 않고, 프로세스가 끝나면 풀린다.
    화면 보호기는 막지 못한다(Microsoft 문서). 그래서 사람이 끈다."""
    flags = ES_CONTINUOUS | ((ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED) if on else 0)
    ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags))


def dll_sha256() -> str | None:
    return hashlib.sha256(PROJECT_DLL.read_bytes()).hexdigest() if PROJECT_DLL.exists() else None


def preflight(args, selected: list[PlannedRun], saved: dict | None) -> list[str]:
    """측정 전 점검. 문제 목록을 돌려준다. 하나라도 있으면 시작하지 않는다."""
    problems = []
    if running := engine_processes():
        problems.append(f"실행 중인 엔진 프로세스: {describe(running)}")
    dirty = dirty_files()
    if dirty and not args.allow_dirty:
        problems.append(f"저장소가 더럽다(--allow-dirty 없음): {dirty}")
    elif dirty:
        print(f"경고: 저장소가 더럽다. 회차 manifest에 남는다: {dirty}")
    bad = [f"{run.run_id}: {reason}" for run in selected if (reason := unready(run))]
    if bad:
        problems.append("실행 불가 회차(--only로 빼거나 값을 채운다): " + "; ".join(bad))
    try:
        check_dll_fresh()
    except LaunchError as error:
        problems.append(str(error))
    if saved and saved.get("dll_sha256") != dll_sha256() and not args.allow_mixed_build:
        problems.append("DLL이 이 세트를 시작할 때와 다르다. 한 세트에 빌드가 섞인다(--allow-mixed-build 없음)")
    free = free_gb(RUNS)
    print(f"남은 디스크 {RUNS.anchor} {free:.1f} GB, {SYSTEM_DRIVE} {free_gb(SYSTEM_DRIVE):.1f} GB")
    if free < args.min_free_gb:
        problems.append(f"남은 디스크 {free:.1f} GB < {args.min_free_gb} GB")
    if free_gb(SYSTEM_DRIVE) < args.min_system_free_gb:
        problems.append(f"시스템 드라이브 {SYSTEM_DRIVE} 남은 공간 < {args.min_system_free_gb} GB")
    stop_file = RUNS / f"{args.run_prefix}_STOP"
    if stop_file.exists():
        problems.append(f"{stop_file.name}가 있다. 지운 뒤 시작한다")
    if saved and saved.get("git_commit") and saved["git_commit"] != git_head() and not args.allow_commit_change:
        problems.append("커밋이 이 세트를 시작할 때와 다르다(--allow-commit-change 없음)")
    env = getattr(args, "env_doc", {}) or {}
    if env:
        problems += [f"실행 환경 프로필: {text}" for text in env_problems(env, placement.logical_processors())]
        problems += [f"PC 상태: {text}" for text in envcheck.fatal(envcheck.snapshot(), env.get("checks") or {})]
    if saved and (saved.get("env") or {}).get("resolved", {}) != json.loads(json.dumps(env)):
        problems.append("실행 환경 프로필이 이 세트를 시작할 때와 다르다")
    return problems


def env_before(ctx: Context) -> str:
    """회차 시작 전 PC 상태(변경 1-2). 고칠 수 없는 것이면 멈출 이유. 금지 프로세스는 기록만 하고 진행한다."""
    if not ctx.env:
        ctx.before = None
        return ""
    snap = envcheck.snapshot()
    ctx.before = snap
    if fatal := envcheck.fatal(snap, ctx.env.get("checks") or {}):
        return "PC 상태(회차 전): " + "; ".join(fatal)
    if found := envcheck.forbidden(snap, ctx.env.get("checks") or {}, ctx.lists):
        print(f"기록: 회차 전 금지 프로세스 {envcheck.describe(found, True)}. 그대로 진행한다", flush=True)
    return ""


def env_after(run: PlannedRun, out: "Outcome", ctx: Context) -> tuple[list[str], list[str], dict]:
    """회차 뒤 PC 상태와 고정 프레임. (다시 측정 사유, 멈출 이유, condition.json에 남길 값)."""
    if not ctx.env:
        return [], [], {}
    checks, manifest = ctx.env.get("checks") or {}, out.manifest or {}
    snap = envcheck.snapshot()
    reasons, stops = [], [f"PC 상태(회차 뒤): {text}" for text in envcheck.fatal(snap, checks)]
    joined = (manifest.get("procs_joined") or {}).get("processes")
    fresh = envcheck.new_since(joined, envcheck.forbidden(snap, checks, ctx.lists)) if joined is not None else []
    if fresh:
        reasons.append(f"금지 프로세스가 시행 중에 뜸: {envcheck.describe(fresh, True)}")
    record = {"before": envcheck.brief(ctx.before, checks, ctx.lists) if ctx.before else None,
              "joined_at": (manifest.get("procs_joined") or {}).get("at"),
              "after": envcheck.brief(snap, checks, ctx.lists), "forbidden_new": envcheck.describe(fresh, True)}
    stats = None
    run_dir = RUNS / run.run_id
    if out.result == "ok":
        try:
            stats = envstats.write(run_dir)
        except Exception as error:  # 요약을 못 내면 고정 프레임을 확인할 수 없다
            stops.append(f"env_stats를 내지 못했다({type(error).__name__}: {error})")
    if stats:
        cfg = run.config()
        low, high = checks.get("fixed_share_min", 0.999), checks.get("fixed_share_max", 0.01)
        for role in ("host", "client"):
            share = stats["frames"][role]["fixed_share"]
            fixed = cfg.fixed_frame and role == "host"
            if fixed and share < low:
                stops.append(f"고정 프레임이 안 걸렸다: {role} 비율 {share:.4f} < {low}")
            if not fixed and share > high:
                stops.append(f"고정 프레임이 켜졌다: {role} 비율 {share:.4f} > {high}")
        record["stats_row"] = envstats.row(run.run_id, stats)
    return reasons, stops, record


class Tee(io.StringIO):
    """run_pair의 출력을 보여 주면서 받아 둔다. REFUSED 코드는 출력에만 있다(launch.py run_pair)."""

    def __init__(self, out):
        super().__init__()
        self.out = out

    def write(self, text: str) -> int:
        self.out.write(text)
        return super().write(text)

    def flush(self) -> None:
        self.out.flush()


@dataclass
class Outcome:
    result: str
    problems: list[str]
    manifest: dict | None
    retry: bool


def read_manifest(run_id: str) -> dict | None:
    path = RUNS / run_id / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def outcome_of(run_id: str, text: str) -> Outcome:
    if refused := re.search(r"^REFUSED (\w+): (.*)$", text, re.M):
        return Outcome(f"refused_{refused[1]}", [refused[2]], None, False)
    manifest = read_manifest(run_id)
    if manifest is None:
        return Outcome("no_manifest", [], None, True)
    problems = manifest.get("problems") or []
    # 코드 12는 설정 검사 실패다(data_schema.md, ValidateLabSettings). 다시 돌려도 같다.
    settled = any(problem.endswith("_exit_code=12") for problem in problems)
    return Outcome(manifest.get("result", "no_result"), problems, manifest, manifest.get("result") != "ok" and not settled)


def client_rtt_ms(run_dir: Path) -> float | None:
    """클라이언트 ExactPing의 시행 구간 중앙값(왕복). 읽지 못하면 None(진행 기록용 값이라 판정에 쓰지 않는다)."""
    path = run_dir / "client_net.csv"
    if not path.exists():
        return None
    try:
        with open(path, encoding="utf-8", newline="") as file:
            values = [float(row["exact_ping_ms"]) for row in csv.DictReader(file) if row["trial_phase"] == "trial"]
    except (KeyError, ValueError, OSError):
        return None
    return round(statistics.median(values), 1) if values else None


def load_rerun_rules() -> list[dict]:
    """등록 파일(docs/criteria.yaml)의 rerun_rules. metric이 없는 R3은 manifest result로 따로 본다."""
    return yaml.safe_load(CRITERIA.read_text(encoding="utf-8"))["rerun_rules"]


def rule_check(run_dir: Path, host_fps: int, rules: list[dict]) -> tuple[list[str], dict]:
    """R1, R2a~c. 지표는 analyze.py와 같은 함수(common.foreground, common.frames), 규칙 적용도 같은 함수(criteria.rerun_rows)다."""
    run = aload.Run(run_dir)
    values = {"run_id": run.id, "set_host_fps": host_fps} | acommon.foreground(run) | acommon.frames(run)
    reasons = [reason for _, reason in acriteria.rerun_rows(pd.DataFrame([values]), rules)]
    if pd.isna(values["fg_left_ratio"]):
        reasons.append("R1 확인 불가: 시행 중 앞 창 표본이 없다")
    return reasons, {key: values[key] for key in ("fg_left_ratio", "host_over_25ms", "host_over_50ms")}


def env_mismatches(run_dir: Path) -> list[str]:
    """check_env.py의 기대값과 다른 항목. 예비 59회차와 S9 추가 2회차는 모두 0이었다."""
    return [f"{item.name}({item.log})={value}" for item, value, _, verdict in check_env.check(run_dir)
            if verdict in ("X", check_env.NOT_FOUND)]


def qos_ok(manifest: dict) -> bool:
    """표 4: 두 프로세스의 전력 조절 해제. launch.pin_qos가 다시 읽어 manifest에 적은 값이다."""
    qos = manifest.get("qos") or {}
    return all({key: (qos.get(name) or {}).get(key) for key in QOS_EXPECTED} == QOS_EXPECTED for name in ("host", "client"))


def drift(manifest: dict, plan: dict, args) -> str:
    """세트를 시작할 때와 빌드·커밋·저장소가 다르면 그 이유. 한 세트는 빌드 하나, 커밋 하나다."""
    dll = (manifest.get("project_dll") or {}).get("sha256")
    if dll and dll != plan["dll_sha256"] and not args.allow_mixed_build:
        return "DLL이 세트를 시작할 때와 다르다"
    git = manifest.get("git") or {}
    if git.get("commit") and plan.get("git_commit") and git["commit"] != plan["git_commit"] and not args.allow_commit_change:
        return f"커밋이 세트를 시작할 때와 다르다({git['commit'][:7]})"
    if git.get("dirty") and not args.allow_dirty:
        return f"저장소가 더럽다: {' '.join(git.get('dirty_files') or [])}"
    return ""


def judge_attempt(run: PlannedRun, out: Outcome, plan: dict, args, rules: list[dict]) -> Verdict:
    """등록 규칙 R1~R3과 실행 환경을 본다. 환경이 어긋난 회차도 유효로 치지 않고, 묶음을 멈춘다."""
    run_dir, manifest = RUNS / run.run_id, out.manifest or {}
    reasons, stops = [], []
    values = {"rtt_client_ms": client_rtt_ms(run_dir)}
    if out.result != "ok":
        reasons.append(f"R3 실행 실패: {out.result}")
        if not out.retry:
            stops.append("설정 검사 실패(코드 12)라 다시 돌려도 같다")
        if placement_stop := [item for item in out.problems if any(mark in item for mark in PLACEMENT_STOPS)]:
            stops.append("우선순위·친화도·코어 수 미적용: " + ", ".join(placement_stop[:4]))
    else:
        try:
            found, measured = rule_check(run_dir, run.condition.fields.get("host_fps", 60), rules)
            mismatched = env_mismatches(run_dir)
        except Exception as error:  # 판정할 수 없는 회차는 유효로 치지 않는다
            found, measured, mismatched = [f"검사 불가: {error!r}"], {}, []
            stops.append(f"다시 측정 검사를 하지 못했다({type(error).__name__})")
        reasons += found
        values |= measured | {"qos_ok": qos_ok(manifest), "env_ok": not mismatched}
        if not values["qos_ok"]:
            stops.append("표 4 조건 위반: 두 프로세스의 전력 조절 해제를 manifest에서 확인하지 못했다")
        if mismatched:
            stops.append("실험 환경 불일치(check_env): " + ", ".join(mismatched[:5]))
    if text := drift(manifest, plan, args):
        stops.append(text)
    reasons += [f"환경: {text}" for text in stops if not text.startswith(("설정 검사", "다시 측정 검사"))]
    connect = out.result != "ok" and "host_joined" not in (manifest.get("stages_s") or {})
    return Verdict("rerun" if reasons else "valid", reasons, connect, values, "; ".join(stops))


def place(run: PlannedRun, tally: Tally, args) -> str:
    """다시 넣을 수 있으면 '다시 넣음'. 아니면 사람이 볼 이유. 상한은 이번 실행에서 센다."""
    if tally.per_run.get(run.run_id, 0) >= args.max_replacements_per_run:
        return "사람 확인: 같은 회차가 다시 걸림"
    if tally.per_condition.get(run.condition.id, 0) >= args.max_replacements_per_condition:
        return f"사람 확인: 조건의 다시 측정이 {args.max_replacements_per_condition}번을 넘음"
    for counter, key in ((tally.per_run, run.run_id), (tally.per_condition, run.condition.id)):
        counter[key] = counter.get(key, 0) + 1
    tally.total += 1
    return "다시 넣음"


def read_progress(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != PROGRESS_COLUMNS:
            raise SystemExit(f"{path.name}의 칸이 이 실행기(S10)와 다르다. 다른 --run-prefix를 쓴다")
        return list(reader)


def append_csv(path: Path, columns: list[str], row: dict) -> None:
    new = not path.exists()
    with open(path, "a", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, columns)
        if new:
            writer.writeheader()
        writer.writerow(row)


def _cell(value):
    if hasattr(value, "item"):  # numpy 값
        value = value.item()
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    return round(value, 4) if isinstance(value, float) else value


def progress_row(ctx: Context, run: PlannedRun, number: int, started: str, elapsed: float, out: Outcome, verdict: Verdict,
                 moved: str, decision: str, note: str = "") -> dict:
    manifest = out.manifest or {}
    stopped, foreground, git = manifest.get("stopped") or {}, manifest.get("foreground") or {}, manifest.get("git") or {}
    row = {"seq": ctx.seq, "invocation": ctx.invocation, "order": run.order, "run_id": run.run_id,
           "group": ",".join(run.condition.groups), "condition_id": run.condition.id, "rep": run.rep, "attempt": number,
           "started_at": started, "elapsed_s": round(elapsed, 1), "result": out.result, "problems": " ".join(out.problems),
           "verdict": verdict.status, "reasons": " / ".join(verdict.reasons), "connect_fail": int(verdict.connect_fail),
           "moved_to": moved, "requeue": decision,
           **{key: _cell(verdict.values.get(key)) for key in ("fg_left_ratio", "host_over_25ms", "host_over_50ms", "qos_ok", "env_ok", "rtt_client_ms")},
           "host_code": (stopped.get("host") or {}).get("code"), "client_code": (stopped.get("client") or {}).get("code"),
           "kind": manifest.get("kind"), "fg_samples": foreground.get("samples"),
           "fg_client_samples": foreground.get("client_game_samples", foreground.get("client_samples")),
           "git_commit": (git.get("commit") or "")[:7], "git_dirty": git.get("dirty"),
           "dll_sha12": ((manifest.get("project_dll") or {}).get("sha256") or "")[:12], "note": note}
    ctx.seq += 1
    return row


def write_condition(run: PlannedRun, doc: dict, seed: int, args, hashes: dict, number: int, verdict: Verdict, invocation: str,
                    env_info: dict | None = None) -> None:
    item = run.condition
    data = {"set": f"{doc['set']}_trial" if args.trial else doc["set"], "prefix": args.run_prefix, "group": ",".join(item.groups),
            "block": ",".join(item.blocks), "blocks": item.blocks, "condition_id": item.id, "aliases": item.aliases,
            "rep": run.rep, "order": run.order, "seed": seed, **item.labels, "launch": item.fields, "conditions_sha256": hashes,
            "attempt": number, "invocation": invocation, "verdict": verdict.status, "reasons": verdict.reasons,
            "rerun_values": {key: _cell(value) for key, value in verdict.values.items()}}
    if env_info:
        data["env"] = env_info
    (RUNS / run.run_id / "condition.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def is_done(run: PlannedRun) -> bool:
    """결과가 ok이고 판정이 valid인 회차. 판정 칸이 없는 S10 전 세트는 결과만 본다. 값이 지금 파일과 다르면 멈춘다."""
    manifest = read_manifest(run.run_id)
    path = RUNS / run.run_id / "condition.json"
    if manifest is None or manifest.get("result") != "ok" or not path.exists():
        return False
    saved = json.loads(path.read_text(encoding="utf-8"))
    if saved["launch"] != run.condition.fields:
        raise SystemExit(f"{run.run_id}: 저장된 조건 값이 지금 파일과 다르다. 다른 --run-prefix를 쓴다")
    return saved.get("verdict", "valid") == "valid"


def retire(run_id: str, kind: str = "fail") -> str:
    """시도 폴더를 <id>_<kind><n>으로 옮기고 새 이름을 돌려준다. 원자료는 지우지 않는다. 폴더가 없으면 빈 문자열."""
    source = RUNS / run_id
    if not source.exists():
        return ""
    number = 1
    while (target := RUNS / f"{run_id}_{kind}{number}").exists():
        number += 1
    for tries_left in range(RETIRE_TRIES - 1, -1, -1):
        try:
            source.rename(target)
            return target.name
        except PermissionError:
            if not tries_left:
                raise
            time.sleep(2)
    return ""


def wait_idle(timeout_s: float) -> bool:
    """다른 세션의 빌드나 에디터가 끝나기를 기다린다. launch의 conflict 거부로 회차를 태우지 않는다."""
    deadline = time.monotonic() + timeout_s
    announced = False
    while running := engine_processes():
        if time.monotonic() > deadline:
            return False
        if not announced:
            print(f"기다림: {describe(running)}", flush=True)
            announced = True
        time.sleep(10)
    return True


def initial_queue(selected: list[PlannedRun], resume: bool, history: list[dict]) -> list[PlannedRun]:
    """처음은 계획 순서. 이어 하기는 안 돈 회차를 계획 순서로 먼저, 걸렸거나 끊긴 회차를 걸린 순서로 뒤에 둔다."""
    todo = [run for run in selected if not (resume and is_done(run))]
    flagged: dict[str, float] = {}
    for row in history:
        if row["verdict"] == "rerun":
            flagged.setdefault(row["run_id"], int(row["seq"]))
    for run in todo:
        if (RUNS / run.run_id).exists():  # 실행기가 회차 도중 죽어 진행 행이 없는 폴더
            flagged.setdefault(run.run_id, math.inf)
    fresh = [run for run in todo if run.run_id not in flagged]
    return fresh + sorted((run for run in todo if run.run_id in flagged), key=lambda run: flagged[run.run_id])


def between_runs(args, plan: dict, ctx: Context, done: int) -> str:
    """회차를 시작하기 전 점검. 멈출 이유, 없으면 빈 문자열. UE 프로세스가 없을 때만 부른다."""
    if args.max_runs is not None and done >= args.max_runs:
        return f"--max-runs {args.max_runs}"
    if ctx.stop_file.exists():
        return f"{ctx.stop_file.name} 파일이 있다"
    for path, limit in ((RUNS, args.min_free_gb), (SYSTEM_DRIVE, args.min_system_free_gb)):
        if (free := free_gb(path)) < limit:
            return f"남은 디스크 {Path(path).anchor} {free:.1f} GB < {limit:g} GB"
    if (dirty := dirty_files()) and not args.allow_dirty:
        return f"저장소가 더러워졌다: {dirty}"
    if plan.get("git_commit") and git_head() != plan["git_commit"] and not args.allow_commit_change:
        return "커밋이 세트를 시작할 때와 다르다"
    if dll_sha256() != plan["dll_sha256"] and not args.allow_mixed_build:
        return "DLL이 세트를 시작할 때와 다르다"
    try:
        check_dll_fresh()
    except LaunchError as error:
        return str(error)
    if not wait_idle(IDLE_WAIT_S):
        return "다른 엔진 프로세스가 끝나지 않음"
    return env_before(ctx)


def attempt(args, doc: dict, run: PlannedRun, seed: int, hashes: dict, plan: dict, ctx: Context, prior: str = "") -> Verdict:
    """한 회차를 한 번 돈다. 판정, condition.json, 폴더 옮기기, 다시 넣기, 진행 행까지 한다.
    prior는 이어 하기 때 끊긴 시도의 폴더를 옮긴 이름이다(진행 행 note에 남긴다)."""
    number = 1 + sum(row["run_id"] == run.run_id for row in read_progress(ctx.progress))
    for _ in range(CONFLICT_WAITS + 1):
        when = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        begin = time.monotonic()
        print(f"\n=== [{run.order}] {run.run_id} 시도 {number}", flush=True)
        tee = Tee(sys.stdout)
        try:
            with contextlib.redirect_stdout(tee):
                run_pair(run.config())
        except KeyboardInterrupt:
            out = Outcome("interrupted", [], read_manifest(run.run_id), False)
            append_csv(ctx.progress, PROGRESS_COLUMNS, progress_row(ctx, run, number, when, time.monotonic() - begin, out,
                                                                    Verdict("rerun", ["사용자 중단"]), "", "끊김"))
            raise
        out = outcome_of(run.run_id, tee.getvalue())
        # 회차 사이에 다른 세션의 빌드가 시작된 경우다. 폴더를 만들기 전 거부라 시도로 세지 않는다.
        if out.result != "refused_conflict" or not wait_idle(IDLE_WAIT_S):
            break
    elapsed = time.monotonic() - begin
    notes = [f"끊긴 시도 폴더를 {prior}로 옮김"] if prior else []
    if out.result.startswith("refused_"):
        # 폴더를 만들기 전 거부라 측정이 아니다. 다시 측정 표에 넣지 않고 이어 하기 때 계획 순서 자리에서 돈다.
        verdict = Verdict("refused", [out.result], stop=f"거부 {out.result.removeprefix('refused_')}: {' '.join(out.problems)}")
        append_csv(ctx.progress, PROGRESS_COLUMNS, progress_row(ctx, run, number, when, elapsed, out, verdict, "", "멈춤", " ".join(notes)))
        return verdict
    verdict = judge_attempt(run, out, plan, args, ctx.rules)
    env_reasons, env_stops, env_record = env_after(run, out, ctx) if (RUNS / run.run_id).exists() else ([], [], {})
    if env_reasons or env_stops:
        verdict.reasons += env_reasons + [f"환경: {text}" for text in env_stops]
        verdict.status = "rerun"
        verdict.stop = "; ".join(filter(None, [verdict.stop, *env_stops]))
    env_info = {"profile": ctx.env.get("name"), "sha256": (plan.get("env") or {}).get("sha256"), "launch": run.env,
                "check": {key: value for key, value in env_record.items() if key != "stats_row"}} if ctx.env else None
    if (RUNS / run.run_id).exists():
        write_condition(run, doc, seed, args, hashes, number, verdict, ctx.invocation, env_info)
    if ctx.env:
        brief_after = env_record.get("after") or {}
        append_csv(RUNS / f"{ctx.prefix}_env.csv", ENV_COLUMNS,
                   {key: _cell(value) for key, value in (env_record.get("stats_row") or {"run_id": run.run_id}).items()}
                   | {"attempt": number, "verdict": verdict.status,
                      "forbidden_before": ((env_record.get("before") or {}).get("forbidden") or ""),
                      "forbidden_new": env_record.get("forbidden_new", ""), "warn": brief_after.get("warn", "")})
    moved, decision = "", "유효"
    if verdict.status == "rerun":
        try:
            moved = retire(run.run_id, "redo" if out.result == "ok" else "fail")
        except PermissionError as error:
            verdict.stop = verdict.stop or f"폴더를 옮기지 못했다: {error}"
        if verdict.stop:
            decision = "멈춤"
        elif ctx.tally.total >= args.max_replacements:
            decision, verdict.stop = "멈춤", f"다시 측정이 상한 {args.max_replacements}회에 닿았다"
        else:
            decision = place(run, ctx.tally, args)
            if decision == "다시 넣음":
                ctx.queue.append(run)
    running = engine_processes() if out.manifest else []
    if running:
        notes.append(f"끝날 때 다른 프로세스: {describe(running)}")
    append_csv(ctx.progress, PROGRESS_COLUMNS, progress_row(ctx, run, number, when, elapsed, out, verdict, moved, decision, " ".join(notes)))
    return verdict


class StatusView:
    """Runs/<prefix>_status.md. 회차 사이에만 쓴다. 임시 파일에 쓴 뒤 바꿔 넣어 열어 볼 때 반쯤 쓴 파일이 보이지 않는다."""

    def __init__(self, ctx: Context, args, plan: dict, selected: list[PlannedRun]):
        self.ctx, self.args, self.plan, self.selected = ctx, args, plan, selected
        self.ids = {run.run_id for run in selected}
        self.began = datetime.datetime.now().astimezone()

    def write(self, current: PlannedRun | None = None, stop: str = "", final: bool = False) -> None:
        try:
            temp = self.ctx.status.with_name(self.ctx.status.name + ".tmp")
            temp.write_text(self.render(current, stop, final), encoding="utf-8")
            os.replace(temp, self.ctx.status)
        except OSError as error:  # 파일을 잠그는 편집기로 열어 둔 경우다. 측정은 계속한다
            print(f"상태 파일을 쓰지 못했다: {error}", flush=True)

    def render(self, current: PlannedRun | None, stop: str, final: bool) -> str:
        rows = [row for row in read_progress(self.ctx.progress) if row["run_id"] in self.ids]
        last = {row["run_id"]: row for row in rows}
        valid = {name for name, row in last.items() if row["verdict"] == "valid"}
        flagged = [row for row in rows if row["verdict"] == "rerun"]
        again = {row["run_id"] for row in flagged}
        human = [row for row in last.values() if row["requeue"].startswith("사람 확인")]
        spent = [float(row["elapsed_s"]) for row in rows if row["invocation"] == self.ctx.invocation]
        per_run = (statistics.mean(spent) if spent else 60 + OVERHEAD_S) + self.args.gap_seconds + CHECK_S
        left_s = (len(self.ctx.queue) + (current is not None)) * per_run
        now = datetime.datetime.now().astimezone()
        if final:
            state = f"**끝났다.** {stop or '대상을 모두 돌았다.'}"
        elif stop:
            state = f"**멈췄다.** {stop}"
        elif current is not None:
            trial_end = now + datetime.timedelta(seconds=STARTUP_S + 5 + current.condition.fields.get("trial_seconds", 60))
            state = f"도는 중: [{current.order}] `{current.run_id}` 시작 {now:%H:%M:%S}, 시행 끝 예상 {trial_end:%H:%M:%S}"
        else:
            state = "회차 사이"
        tally = self.ctx.tally
        disks = ", ".join(f"{Path(path).anchor} {free_gb(path):.1f} GB" for path in (RUNS, SYSTEM_DRIVE))
        lines = [f"# 진행 상황 `{self.ctx.prefix}`", "",
                 f"세트 {self.plan['set']}{'(시험)' if self.args.trial else ''}, 시드 {self.plan['seed']}, DLL `{self.plan['dll_sha256'][:12]}`, "
                 f"커밋 `{(self.plan.get('git_commit') or '')[:7]}`. 갱신 {now:%Y-%m-%d %H:%M:%S}, 이번 실행 시작 {self.began:%H:%M:%S}, "
                 f"남은 예상 {left_s / 60:.0f}분(끝 예상 {now + datetime.timedelta(seconds=left_s):%H:%M}). "
                 f"실행 환경 `{self.ctx.env.get('name', 'S10(프로필 없음)')}`.", "",
                 state, "",
                 "시행 중에 이 파일을 열면 클라이언트 창이 뒤로 가 그 회차가 R1로 다시 측정될 수 있다(실행기가 다시 넣는다).", "",
                 "| 계획 | 유효 | 남음 | 남은 것 중 다시 넣은 회차 | 사람 확인 | 시도 | 다시 측정된 시도 |", "|---|---|---|---|---|---|---|",
                 f"| {len(self.ids)} | {len(valid)} | {len(self.ids) - len(valid)} | {sum(run.run_id in again for run in self.ctx.queue)} | "
                 f"{len(human)} | {len(rows)} | {len(flagged)} |", "",
                 "## 멈춤 조건", "",
                 f"- 연속 다시 측정 사유 {len(tally.streak)}/{self.args.max_consecutive_fails}(그중 접속 실패 {sum(tally.streak)})",
                 f"- 이번 실행에서 다시 넣은 수 {tally.total}/{self.args.max_replacements}(회차당 {self.args.max_replacements_per_run}번, "
                 f"조건당 {self.args.max_replacements_per_condition}번까지)",
                 f"- 남은 디스크 {disks}(최소 {self.args.min_free_gb:g}, {self.args.min_system_free_gb:g} GB)",
                 f"- 멈춤 파일 `{self.ctx.stop_file.name}`: {'있음' if self.ctx.stop_file.exists() else '없음'}", "",
                 "## 다시 측정", ""]
        lines += (["| 순번 | 회차 | 시도 | 사유 | 옮긴 폴더 | 처리 |", "|---|---|---|---|---|---|"]
                  + [f"| {row['seq']} | `{row['run_id']}` | {row['attempt']} | {row['reasons']} | {row['moved_to'] or '-'} | {row['requeue']} |"
                     for row in flagged] if flagged else ["없음."])
        lines += ["", "## 조건별 유효 회차", "", "| 조건 | 블록 | 유효 | 계획 | 다시 측정 |", "|---|---|---|---|---|"]
        by_condition: dict[str, list[PlannedRun]] = {}
        for run in self.selected:
            by_condition.setdefault(run.condition.id, []).append(run)
        for name, runs in by_condition.items():
            lines.append(f"| `{name}` | {','.join(runs[0].condition.blocks)} | {sum(run.run_id in valid for run in runs)} | {len(runs)} | "
                         f"{sum(row['condition_id'] == name for row in flagged)} |")
        lines += ["", "## 최근 시도 10개", "", "| 순번 | 회차 | 시도 | 시작 | 결과 | 판정 | 실측 왕복 ms | 걸린 초 |", "|---|---|---|---|---|---|---|---|"]
        lines += [f"| {row['seq']} | `{row['run_id']}` | {row['attempt']} | {row['started_at'][11:19]} | {row['result']} | {row['verdict']} | "
                  f"{row['rtt_client_ms']} | {row['elapsed_s']} |" for row in rows[-10:]]
        return "\n".join(lines) + "\n"


def valid_ids(selected: list[PlannedRun], progress: Path) -> set[str]:
    last = {row["run_id"]: row for row in read_progress(progress)}
    return {run.run_id for run in selected if run.run_id in last and last[run.run_id]["verdict"] == "valid"}


def summarize(ctx: Context, selected: list[PlannedRun], started: float, done: int, stop_reason: str, code: int) -> None:
    ids = [run.run_id for run in selected]
    rows = [row for row in read_progress(ctx.progress) if row["run_id"] in set(ids)]
    last = {row["run_id"]: row for row in rows}
    valid = [last[name] for name in ids if name in last and last[name]["verdict"] == "valid"]
    flagged = [row for row in rows if row["verdict"] == "rerun"]
    human = [row for row in last.values() if row["requeue"].startswith("사람 확인")]
    kinds = Counter(reason.split(" ", 1)[0].rstrip(":") for row in flagged for reason in row["reasons"].split(" / ") if reason)
    lines = [f"대상 {len(ids)}, 유효 {len(valid)}, 다시 측정 {len(flagged)}"
             + (f"({', '.join(f'{name} {count}' for name, count in sorted(kinds.items()))})" if kinds else "")
             + f", 사람 확인 {len(human)}, 안 돎 {len(ids) - len(last)}, 시도 {len(rows)}",
             f"이번 실행 시도 {done}, 걸린 시간 {(time.monotonic() - started) / 60:.1f}분"]
    if stop_reason:
        lines.append(f"도중에 멈춤: {stop_reason}")
    lines += [f"다시 측정 {row['run_id']} 시도 {row['attempt']}: {row['reasons']} → {row['moved_to'] or '-'}, {row['requeue']}" for row in flagged]
    left = [row for row in valid if row["fg_samples"] and row["fg_samples"] != row["fg_client_samples"]]
    lines.append(f"게임 창이 아닌 앞 창 표본이 있는 유효 회차 {len(left)}/{len(valid)}" + (f": {' '.join(row['run_id'] for row in left)}" if left else ""))
    rtts = [float(row["rtt_client_ms"]) for row in valid if row["rtt_client_ms"]]
    if rtts:
        lines.append(f"클라이언트 왕복(실측) {min(rtts):.1f}~{max(rtts):.1f} ms. 회차별 값은 {ctx.progress.name}")
    lines.append(f"DLL {len({row['dll_sha12'] for row in valid})}종, 커밋 {sorted({row['git_commit'] for row in valid})}")
    text = "\n".join(lines) + "\n"
    print(text)
    (RUNS / f"{ctx.prefix}_summary.txt").write_text(text, encoding="utf-8")
    append_csv(RUNS / f"{ctx.prefix}_invocations.csv", INVOCATION_COLUMNS,
               {"invocation": ctx.invocation, "ended_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                "attempts": done, "valid": len(valid), "planned": len(ids), "stop_reason": stop_reason, "exit_code": code})


def execute(args, doc: dict, selected: list[PlannedRun], seed: int, hashes: dict, plan: dict) -> int:
    ctx = Context(args.run_prefix, datetime.datetime.now().astimezone().isoformat(timespec="seconds"), load_rerun_rules(), [],
                  env=getattr(args, "env_doc", {}) or {}, lists=load_lists() if getattr(args, "env_doc", None) else {})
    if ctx.env:
        print(f"실행 환경 {ctx.env.get('name')}: 실행기 친화도 {placement.set_self_affinity(ctx.env['affinity'].get('runner', 0))}", flush=True)
    history = read_progress(ctx.progress)
    ctx.seq = len(history) + 1
    ctx.queue = initial_queue(selected, args.resume, history)
    view = StatusView(ctx, args, plan, selected)
    started, done, stop_reason, code = time.monotonic(), 0, "", 0
    print(f"건너뜀 {len(selected) - len(ctx.queue)}, 실행 {len(ctx.queue)}. 예상 {estimate_s(ctx.queue, args.gap_seconds) / 60:.0f}분", flush=True)
    try:
        while ctx.queue:
            if stop_reason := between_runs(args, plan, ctx, done):
                break
            run = ctx.queue.pop(0)
            prior = retire(run.run_id, "fail")  # 재개 때 끊긴 회차의 폴더
            view.write(current=run)
            verdict = attempt(args, doc, run, seed, hashes, plan, ctx, prior)
            done += 1
            ctx.tally.streak = ctx.tally.streak + [verdict.connect_fail] if verdict.status == "rerun" else []
            if verdict.stop:
                stop_reason = f"{run.run_id}: {verdict.stop}"
            elif len(ctx.tally.streak) >= args.max_consecutive_fails:
                kind = "접속 실패" if all(ctx.tally.streak) else "다시 측정 사유"
                stop_reason = f"연속 {len(ctx.tally.streak)}회 {kind}"
            view.write(stop=stop_reason)
            if stop_reason:
                break
            if ctx.queue:
                time.sleep(args.gap_seconds)
    except KeyboardInterrupt:
        stop_reason, code = "사용자 중단", 130
    code = code or (1 if stop_reason or len(valid_ids(selected, ctx.progress)) < len(selected) else 0)
    summarize(ctx, selected, started, done, stop_reason, code)
    view.write(stop=stop_reason, final=True)
    return code


def precheck_ref(prefix: str) -> dict | None:
    """측정 직전 사전 점검(tools/s10_precheck.py) 파일의 해시와 시각. 없으면 경고만 한다."""
    path = RUNS / f"{prefix}_precheck.md"
    if not path.exists():
        print(f"경고: {path.name}가 없다. 사전 점검(tools/s10_precheck.py)을 먼저 돌리기를 권한다", flush=True)
        return None
    return {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "modified_at": datetime.datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")}


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", required=True, choices=tuple(SET_FILES))
    parser.add_argument("--env", type=Path, help="S12 실행 환경 프로필(envs/*.yaml). 없으면 S10과 같다. 본 측정(--set main, --trial 아님)은 반드시 준다")
    parser.add_argument("--seed", type=int, help="순서 섞기. 없으면 시각으로 정해 plan.json에 남긴다")
    parser.add_argument("--reps", type=int, help="모든 조건의 반복 수를 덮어쓴다. 본 측정(--set main)은 --trial일 때만")
    parser.add_argument("--only", help="묶음 이름, 쉼표로 여럿. 예: A_inj 또는 A,B. 본 측정은 --trial일 때만")
    parser.add_argument("--conditions", help="조건 이름(겹침 별칭 포함), 쉼표로 여럿. 예: B_rtt400,D_h30_rtt200")
    parser.add_argument("--trial", action="store_true", help="시험 실행. condition.json의 set을 <세트>_trial로 적어 분석이 판정으로 치지 않는다")
    parser.add_argument("--dry-run", action="store_true", help="회차 목록과 예상 시간만 낸다")
    parser.add_argument("--resume", action="store_true", help="판정이 valid인 회차를 건너뛰고, 안 돈 회차 다음에 걸렸던 회차를 돈다")
    parser.add_argument("--max-consecutive-fails", type=int, default=3, help="다시 측정 사유(접속 실패 포함)가 연속 이만큼이면 멈춘다")
    parser.add_argument("--max-replacements-per-run", type=int, default=1, help="한 회차를 다시 넣는 횟수. 넘으면 사람이 본다")
    parser.add_argument("--max-replacements-per-condition", type=int, default=2, help="한 조건의 회차를 다시 넣는 횟수 합. 넘으면 사람이 본다")
    parser.add_argument("--max-replacements", type=int, default=19, help="이번 실행에서 다시 넣는 횟수 합. 닿으면 멈춘다(190의 10%%)")
    parser.add_argument("--max-runs", type=int, help="이번 실행에서 이만큼만 시도한다")
    parser.add_argument("--run-prefix", default="")
    parser.add_argument("--gap-seconds", type=float, default=5, help="회차 사이 대기(초)")
    parser.add_argument("--allow-dirty", action="store_true", help="저장소가 더러워도 돈다. 회차 manifest에 남는다")
    parser.add_argument("--allow-mixed-build", action="store_true", help="세트 안에서 DLL이 달라도 계속한다")
    parser.add_argument("--allow-commit-change", action="store_true", help="세트 도중 커밋이 바뀌어도 계속한다. 이유를 보고에 적는다")
    parser.add_argument("--min-free-gb", type=float, default=5)
    parser.add_argument("--min-system-free-gb", type=float, default=1, help="시스템 드라이브의 최소 남은 공간")
    args = parser.parse_args(argv)
    if not args.dry_run and not args.run_prefix:
        parser.error("--run-prefix가 필요하다")
    if args.set == "main" and not args.trial and not args.dry_run and (args.reps or args.conditions or args.only):
        parser.error("본 측정은 190회차를 다 돈다. 일부만 돌리는 시험은 --trial을 붙인다")
    if args.trial and args.run_prefix == "main":
        parser.error("시험 실행은 main 접두어를 쓰지 않는다")
    if args.set == "main" and not args.trial and not args.dry_run and args.env is None:
        parser.error("본 측정은 --env(실행 환경 프로필)를 준다. S10과 같은 환경이면 --env envs/s10.yaml")
    args.env_doc = load_env(args.env)
    env_fields = env_launch(args.env_doc)

    doc, decisions, hashes = load_set(args.set)
    conditions = expand(doc, decisions)
    plan_path = RUNS / f"{args.run_prefix}_plan.json"
    saved = None
    if not args.dry_run:
        if args.resume and not plan_path.exists():
            raise SystemExit(f"{plan_path}가 없다. --resume 없이 시작한다")
        if not args.resume and plan_path.exists():
            raise SystemExit(f"{plan_path}가 이미 있다. --resume을 붙이거나 다른 --run-prefix를 쓴다")
        if args.resume:
            saved = json.loads(plan_path.read_text(encoding="utf-8"))
            for key, value in (("seed", args.seed), ("reps", args.reps), ("set", args.set)):
                if value is not None and value != saved[key]:
                    raise SystemExit(f"--{key} {value}가 저장된 값 {saved[key]}와 다르다")
            if saved.get("trial", False) != args.trial:
                raise SystemExit("--trial 여부가 이 세트를 시작할 때와 다르다")
    seed = saved["seed"] if saved else args.seed if args.seed is not None else int(time.time())
    reps = saved["reps"] if saved else args.reps
    runs = build_plan(conditions, args.run_prefix or "dry", seed, doc.get("shuffle", "all"), reps, env_fields)
    check_counts(doc, runs, reps)
    if saved and [run.run_id for run in runs] != saved["order"]:
        raise SystemExit("저장된 순서와 다르다. 조건 파일이 바뀌었다. 다른 --run-prefix를 쓴다")

    selected = runs
    if args.only:
        wanted = args.only.split(",")
        if unknown := [name for name in wanted if name not in doc["groups"]]:
            parser.error(f"모르는 묶음: {unknown}")
        selected = [run for run in runs if set(run.condition.groups) & set(wanted)]
    if args.conditions:
        names = {name: item.id for item in conditions for name in (item.id, *item.aliases)}
        wanted = args.conditions.split(",")
        if unknown := [name for name in wanted if name not in names]:
            parser.error(f"모르는 조건: {unknown}")
        chosen = {names[name] for name in wanted}
        selected = [run for run in selected if run.condition.id in chosen]

    if args.dry_run:
        print(f"시드 {seed}")
        print_plan(selected, doc, decisions, conditions, args.gap_seconds)
        return 0

    if problems := preflight(args, selected, saved):
        print("시작하지 않는다:\n- " + "\n- ".join(problems))
        return 1
    plan = saved or {"set": args.set, "seed": seed, "reps": reps, "shuffle": doc.get("shuffle", "all"), "conditions_sha256": hashes,
                     "order": [run.run_id for run in runs], "selected": [run.run_id for run in selected], "dll_sha256": dll_sha256(),
                     "git_commit": git_head(), "created_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                     "trial": args.trial, "criteria_sha256": hashlib.sha256(CRITERIA.read_bytes()).hexdigest(),
                     "limits": {name: getattr(args, name) for name in LIMIT_FIELDS}, "precheck": precheck_ref(args.run_prefix),
                     "env": {"path": args.env.as_posix() if args.env else None,
                             "sha256": hashlib.sha256(args.env.read_bytes()).hexdigest() if args.env else None,
                             "resolved": json.loads(json.dumps(args.env_doc)), "launch": env_fields}}
    if not saved:
        plan_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    keep_awake(True)
    try:
        return execute(args, doc, selected, seed, hashes, plan)
    finally:
        keep_awake(False)


if __name__ == "__main__":
    sys.exit(main())
