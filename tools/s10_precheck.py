"""본 측정 사전 점검(S10). 읽기만 하고 결과를 Runs/<prefix>_precheck.md에 쓴다. 막는 항목이 하나라도 있으면 1을 돌려준다.
본다: git과 사전 등록 파일, 태그 뒤 도구 변경, 빌드 식별값, 조건표와 수정본 1차 표 6의 대조, 입력 파일, 회차 수·순서·시드, 예상 시간,
PC 상태(전원, 절전, 화면 보호기, 업데이트 일시 중지, 창이 있는 프로그램, 디스크). PC 상태는 엔진 프로세스와 디스크 말고는 경고만 한다."""
import argparse
import ctypes
import datetime
import hashlib
import json
import re
import subprocess
import sys
import winreg
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import run_conditions as rc  # noqa: E402
from cmclab.launch import (BUILD_VERSION, PROJECT_DLL, RUNS, SOURCE_DIR, LaunchConfig, LaunchError, build_commands,  # noqa: E402
                           check_dll_fresh)
from cmclab.procs import describe, engine_processes  # noqa: E402

TAG = "prereg-v1"
REGISTERED = ("docs/criteria.yaml", "docs/hypotheses_and_criteria.md", "conditions/decisions.yaml", "conditions/main.yaml")
SEED = 20261102
EXPECTED_CONDITIONS, EXPECTED_RUNS = 38, 190
RESIDENT = re.compile(r"riot|discord|soop|onedrive|chrome|msedge$|firefox|whale|steam|kakaotalk|teams|slack", re.I)
DESKTOP = r"Control Panel\Desktop"
UPDATE = r"SOFTWARE\Microsoft\WindowsUpdate\UX\Settings"
KEYS = ("rtt_ms", "loss_pct", "host_fps", "client_fps", "mpes", "adj_interval", "input_file", "trial_seconds", "inject_mode",
        "inject_delta", "inject_start", "inject_duration", "inject_period", "inject_count", "pawn_type")
DEFAULTS = {key: LaunchConfig.__dataclass_fields__[key].default for key in KEYS}

# 수정본 1차 표 6과 S10 지시문의 38개 조건. conditions/main.yaml과 따로 적어 서로 대조한다.
BASE = {"rtt_ms": 100, "loss_pct": 0, "host_fps": 60, "client_fps": 60, "mpes": 3.0, "adj_interval": 0.1,
        "input_file": "Inputs/straight.csv", "trial_seconds": 60, "inject_mode": "None", "pawn_type": "character"}
SUSTAINED = {"inject_mode": "Sustained", "inject_delta": -30, "inject_start": 5}
PULSE = {"inject_mode": "Pulse", "inject_delta": -25, "inject_start": 5, "inject_duration": 0.5, "inject_period": 5, "inject_count": 4}
INPUTS = {"Inputs/straight.csv": {"pattern": "straight"},
          "Inputs/rotate_240.csv": {"pattern": "rotate", "yaw_rate_deg_s": 240.0},
          "Inputs/irregular_s1.csv": {"pattern": "irregular", "seed": "1"},
          "Inputs/stopgo_1_2.csv": {"pattern": "stopgo", "stop_s": 1.0, "go_s": 2.0}}
MIN_INPUT_S = 65  # 준비 5초 + 시행 60초


def expected_conditions() -> dict[str, dict]:
    """블록 A 9, B 5, C 9, D 6, E 10. D_h60_rtt100은 A_mbase_a01과 값이 같아 하나로 친다."""
    out = {}
    for m_name, mpes in (("mlow", 0.25), ("mbase", 3.0), ("mhigh", 25.0)):
        for a_name, adj in (("a005", 0.05), ("a01", 0.1), ("a02", 0.2)):
            out[f"A_{m_name}_{a_name}"] = BASE | SUSTAINED | {"mpes": mpes, "adj_interval": adj}
    for rtt in (0, 50, 100, 200, 400):
        out[f"B_rtt{rtt}"] = BASE | PULSE | {"rtt_ms": rtt}
    for loss in (0, 2, 5):
        for name, path in (("straight", "Inputs/straight.csv"), ("rotate", "Inputs/rotate_240.csv"), ("irregular", "Inputs/irregular_s1.csv")):
            out[f"C_l{loss}_{name}"] = BASE | {"loss_pct": loss, "input_file": path}
    for fps in (60, 45, 30):
        for rtt in (100, 200):
            out[f"D_h{fps}_rtt{rtt}"] = BASE | SUSTAINED | {"host_fps": fps, "rtt_ms": rtt}
    for rtt in (0, 50, 100, 200, 400):
        out[f"E_baseline_rtt{rtt}"] = BASE | {"rtt_ms": rtt, "input_file": "Inputs/stopgo_1_2.csv", "pawn_type": "baseline",
                                            "mpes": None, "adj_interval": None}
        out[f"E_character_rtt{rtt}"] = BASE | {"rtt_ms": rtt, "input_file": "Inputs/stopgo_1_2.csv"}
    if out.pop("D_h60_rtt100") != out["A_mbase_a01"]:
        raise SystemExit("표 6의 겹침 전제(A 기본 = D 60fps·100ms)가 깨졌다")
    return out


class Report:
    def __init__(self):
        self.lines, self.blocking, self.warnings = [], [], []

    def head(self, title: str) -> None:
        self.lines += ["", f"## {title}", ""]

    def ok(self, text: str) -> None:
        self.lines.append(f"- {text}")

    def warn(self, text: str) -> None:
        self.warnings.append(text)
        self.lines.append(f"- 경고: {text}")

    def block(self, text: str) -> None:
        self.blocking.append(text)
        self.lines.append(f"- **막음**: {text}")


def git(*args: str) -> str:
    """끝 공백만 지운다. porcelain 첫 줄의 상태 글자(' M')가 잘리지 않게 한다."""
    return subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=REPO, capture_output=True, text=True,
                          encoding="utf-8", check=True).stdout.rstrip()


def _time(stamp: float) -> str:
    return datetime.datetime.fromtimestamp(stamp).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def check_git(report: Report) -> None:
    report.head("1. git과 사전 등록")
    head, tag = git("rev-parse", "HEAD"), git("rev-parse", f"{TAG}^{{commit}}")
    report.ok(f"HEAD `{head}` {git('log', '-1', '--format=%ad %s', '--date=iso')}")
    report.ok(f"태그 `{TAG}` → `{tag}` {git('log', '-1', '--format=%ad %s', '--date=iso', tag)}. 태그 뒤 커밋 {git('rev-list', '--count', f'{tag}..HEAD')}개")
    for path in REGISTERED:
        same = git("rev-parse", f"{tag}:{path}") == git("hash-object", path)
        digest = hashlib.sha256((REPO / path).read_bytes()).hexdigest()
        (report.ok if same else report.block)(f"등록 파일 `{path}`: 태그와 {'같다' if same else '다르다'}(sha256 `{digest[:16]}`)")
    stat = git("diff", "--stat", tag, "HEAD", "--", *rc.RUNNER_PATHS)
    report.lines += ["", "태그 뒤 측정·분석 도구 변경(`git diff --stat prereg-v1 HEAD -- <실행기가 보는 경로>`):", "", "```", stat or "(없음)", "```"]
    dirty = git("status", "--porcelain", "--", *rc.RUNNER_PATHS).splitlines()
    if dirty:
        report.block(f"측정 경로가 더럽다: {dirty}")
    other = [line for line in git("status", "--porcelain").splitlines() if line not in dirty]
    if other:
        report.ok(f"측정 경로 밖의 변경 {len(other)}개(막지 않음): {', '.join(line[3:] for line in other)}")
    if not git("remote"):
        report.warn("원격 저장소가 없다. 사전 등록의 증거가 이 PC의 커밋 시각뿐이다(S10 결정 7)")


def check_build(report: Report) -> None:
    report.head("2. 빌드 식별값")
    data, stat = PROJECT_DLL.read_bytes(), PROJECT_DLL.stat()
    digest = hashlib.sha256(data).hexdigest()
    report.ok(f"`Binaries/Win64/{PROJECT_DLL.name}` sha256 `{digest}`, {stat.st_size:,} 바이트, 수정 {_time(stat.st_mtime)}")
    newest = max((path for path in SOURCE_DIR.rglob("*") if path.suffix in {".h", ".cpp"}), key=lambda path: path.stat().st_mtime)
    report.ok(f"가장 새 소스 `{newest.relative_to(REPO).as_posix()}` {_time(newest.stat().st_mtime)}. "
              f"Source 마지막 커밋 {git('log', '-1', '--format=%h %ad %s', '--date=iso', '--', 'Source')}")
    try:
        check_dll_fresh()
        report.ok("DLL이 소스보다 새것이다(check_dll_fresh)")
    except LaunchError as error:
        report.block(str(error))
    version = json.loads(BUILD_VERSION.read_text(encoding="utf-8"))
    report.ok(f"엔진 {version['MajorVersion']}.{version['MinorVersion']}.{version['PatchVersion']}, Changelist {version['Changelist']}, {version['BranchName']}")
    prelim = RUNS / "pre_plan.json"
    if prelim.exists():
        same = json.loads(prelim.read_text(encoding="utf-8")).get("dll_sha256") == digest
        report.ok(f"예비 측정(`pre_plan.json`)과 {'같은' if same else '다른'} DLL")


def _arg(cmd: list[str], prefix: str) -> str:
    return next((item.split("=", 1)[1] for item in cmd if item.startswith(prefix)), "")


def _inject(values: dict) -> str:
    if values["inject_mode"] == "Sustained":
        return f"유지형 {values['inject_delta']:g} cm/s, 시작 {values['inject_start']:g}초"
    if values["inject_mode"] == "Pulse":
        return (f"순간형 {values['inject_delta']:g} cm/s, {values['inject_duration']:g}초, {values['inject_period']:g}초마다 "
                f"{values['inject_count']}번, 시작 {values['inject_start']:g}초")
    return "없음"


def compare(items: list, want: dict[str, dict]) -> tuple[list[str], int]:
    by_id = {item.id: item for item in items}
    rows, bad = [], 0
    for cid in sorted(set(want) | set(by_id)):
        expected, item = want.get(cid), by_id.get(cid)
        if expected is None or item is None:
            rows.append(f"| `{cid}` | {'조건표에만 있다' if expected is None else '조건표에 없다'} | | | | | | | | | | X |")
            bad += 1
            continue
        got = {key: item.fields.get(key, DEFAULTS[key]) for key in KEYS}
        diffs = [key for key in KEYS if got[key] != expected.get(key, DEFAULTS[key])]
        host, client = build_commands(LaunchConfig(run_id="precheck", **item.fields), RUNS / "precheck")
        lag, loss = (_arg(host, "-PktLag="), _arg(client, "-PktLag=")), (_arg(host, "-PktLoss="), _arg(client, "-PktLoss="))
        if lag != (str(got["rtt_ms"] // 2),) * 2 or loss != ("0", str(got["loss_pct"])):
            diffs.append("PktLag·PktLoss")
        if item.reps != 5 or got["trial_seconds"] != 60:
            diffs.append("반복·시행")
        bad += bool(diffs)
        alias = f" (= {', '.join(item.aliases)})" if item.aliases else ""
        mpes = "-" if got["mpes"] is None else f"{got['mpes']:g}"
        adj = "-" if got["adj_interval"] is None else f"{got['adj_interval']:g}"
        rows.append(f"| `{cid}` | {','.join(item.blocks)}{alias} | {item.reps} | {got['rtt_ms']} ({lag[0]}/{lag[1]}) | {loss[0]}/{loss[1]} | "
                    f"{got['host_fps']}/{got['client_fps']} | {mpes} | {adj} | {Path(got['input_file']).stem} | {_inject(got)} | "
                    f"{got['pawn_type']} | {'O' if not diffs else 'X ' + ', '.join(diffs)} |")
    return rows, bad


def _input_meta(path: Path) -> tuple[dict, dict]:
    meta = dict(line[2:].split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("# ") and "=" in line)
    return meta, json.loads(meta.get("params", "{}"))


def check_conditions(report: Report, prefix: str, gap_s: float) -> None:
    report.head("3. 조건표 대조(수정본 1차 표 6, S10 지시문)")
    doc, decisions, hashes = rc.load_set("main")
    items = rc.expand(doc, decisions)
    rows, bad = compare(items, expected_conditions())
    report.lines += ["| 조건 | 블록 태그 | 반복 | 왕복 ms(편도 호스트/클라) | 손실 % 호스트/클라 | fps 호스트/클라 | 허용 기준 cm² | 간격 초 | 입력 | 주입 | 폰 | 일치 |",
                     "|---|---|---|---|---|---|---|---|---|---|---|---|", *rows, ""]
    (report.ok if not bad and len(items) == EXPECTED_CONDITIONS else report.block)(
        f"조건 {len(items)}개(기대 {EXPECTED_CONDITIONS}), 값이 다른 조건 {bad}")
    runs = rc.build_plan(items, prefix, SEED, doc["shuffle"], None)
    passes = [runs[index:index + len(items)] for index in range(0, len(runs), len(items))]
    balanced = all(len({run.condition.id for run in part}) == len(items) for part in passes)
    (report.ok if len(runs) == EXPECTED_RUNS and balanced else report.block)(
        f"회차 {len(runs)}(기대 {EXPECTED_RUNS}), 시드 {SEED}, 섞기 `{doc['shuffle']}`, 패스 {len(passes)}개가 모두 조건을 한 번씩 담음: {balanced}")
    report.ok("처음 3: " + ", ".join(run.run_id for run in runs[:3]) + ". 끝 3: " + ", ".join(run.run_id for run in runs[-3:]))
    report.ok(f"예상 {rc.estimate_s(runs, gap_s) / 60:.0f}분(회차당 시행 60 + 오버헤드 {rc.OVERHEAD_S} + 대기 {gap_s:g} + 조회·검사 {rc.CHECK_S}초, 다시 측정 제외)")
    report.ok("조건 파일 sha256: " + ", ".join(f"`{name}` `{digest[:16]}`" for name, digest in hashes.items()))
    for path, want in INPUTS.items():
        meta, params = _input_meta(REPO / path)
        good = (meta.get("pattern") == want["pattern"] and params.get("duration", 0) >= MIN_INPUT_S
                and all((meta if key == "seed" else params).get(key) == value for key, value in want.items() if key != "pattern"))
        digest = hashlib.sha256((REPO / path).read_bytes()).hexdigest()[:16]
        (report.ok if good else report.block)(f"입력 `{path}`: pattern={meta.get('pattern')}, 길이 {params.get('duration')}초, "
                                               f"{ {k: v for k, v in want.items() if k != 'pattern'} } {'O' if good else 'X'}(sha256 `{digest}`)")


class _PowerStatus(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]


def _powercfg_ac(subgroup: str, setting: str) -> int | None:
    """현재 구성표의 AC 값(초). 출력의 마지막 두 16진 값이 AC, DC 순이다."""
    out = subprocess.run(["powercfg", "/query", "SCHEME_CURRENT", subgroup, setting], capture_output=True).stdout.decode("mbcs", "replace")
    values = re.findall(r"0x([0-9a-fA-F]{8})", out)
    return int(values[-2], 16) if len(values) >= 2 else None


def _reg(root, path: str, name: str):
    try:
        with winreg.OpenKey(root, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def _names(script: str) -> list[str]:
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                         encoding="utf-8-sig", errors="replace").stdout
    return sorted({line.strip() for line in out.splitlines() if line.strip()})


def check_environment(report: Report, prefix: str, args) -> None:
    report.head("4. PC 상태(읽기만 함)")
    scheme = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True).stdout.decode("mbcs", "replace").strip()
    report.ok(f"전원 구성표: {scheme.rsplit('(', 1)[-1].rstrip(')')}(예비 측정 때 '균형 조정', docs/env/S1_environment.md)")
    status = _PowerStatus()
    ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))
    (report.ok if status.ACLineStatus == 1 else report.warn)(f"AC 전원 {'연결' if status.ACLineStatus == 1 else '안 됨'}, 배터리 {status.BatteryLifePercent}%")
    for label, subgroup, setting in (("절전(대기)", "SUB_SLEEP", "STANDBYIDLE"), ("최대 절전", "SUB_SLEEP", "HIBERNATEIDLE"),
                                     ("모니터 끄기", "SUB_VIDEO", "VIDEOIDLE"), ("디스크 끄기", "SUB_DISK", "DISKIDLE")):
        value = _powercfg_ac(subgroup, setting)
        (report.ok if value == 0 else report.warn)(f"{label} AC {'알 수 없음' if value is None else f'{value}초'}(0이어야 한다)")
    active, exe = _reg(winreg.HKEY_CURRENT_USER, DESKTOP, "ScreenSaveActive"), _reg(winreg.HKEY_CURRENT_USER, DESKTOP, "SCRNSAVE.EXE")
    timeout = _reg(winreg.HKEY_CURRENT_USER, DESKTOP, "ScreenSaveTimeOut")
    on = active == "1" and bool(exe)
    (report.warn if on else report.ok)(f"화면 보호기 {'켜짐(' + Path(exe).name + ', ' + str(timeout) + '초)' if on else '꺼짐'}")
    pause = _reg(winreg.HKEY_LOCAL_MACHINE, UPDATE, "PauseUpdatesExpiryTime")
    start, end = _reg(winreg.HKEY_LOCAL_MACHINE, UPDATE, "ActiveHoursStart"), _reg(winreg.HKEY_LOCAL_MACHINE, UPDATE, "ActiveHoursEnd")
    paused = bool(pause) and pause > datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (report.ok if paused else report.warn)(f"Windows 업데이트 일시 중지 {'~' + pause if paused else '안 됨'}, 사용 시간 {start}~{end}시")
    windows = _names("Get-Process | Where-Object { $_.MainWindowTitle } | ForEach-Object { $_.ProcessName }")
    report.ok(f"창이 있는 프로그램(이름만): {', '.join(windows) or '없음'}")
    resident = [name for name in _names("Get-Process | ForEach-Object { $_.ProcessName }") if RESIDENT.search(name)]
    (report.warn if resident else report.ok)(f"끌 상주 프로그램: {', '.join(resident) or '없음'}")
    running = engine_processes()
    (report.block if running else report.ok)(f"실행 중인 엔진·빌드 프로세스: {describe(running) or '없음'}")
    for path, limit in ((RUNS, args.min_free_gb), (rc.SYSTEM_DRIVE, args.min_system_free_gb)):
        free = rc.free_gb(path)
        (report.ok if free >= limit else report.block)(f"남은 디스크 {Path(path).anchor} {free:.1f} GB(최소 {limit:g} GB)")
    if (RUNS / f"{prefix}_STOP").exists():
        report.block(f"`Runs/{prefix}_STOP`이 있다. 지운다")
    if (RUNS / f"{prefix}_plan.json").exists() and not args.resume:
        report.block(f"`Runs/{prefix}_plan.json`이 있다. 처음 시작이면 접두어를 바꾸고, 이어 하기면 --resume")


def check_s12_env(report: Report, path: Path) -> None:
    """S12 실행 환경 프로필과 PC 상태. 사람이 있는 시작 전 점검이라 금지 프로세스도 막는다(계획 변경 1-2)."""
    from cmclab import envcheck, placement  # noqa: PLC0415
    report.head(f"6. S12 실행 환경 (`{path.as_posix()}`)")
    env = rc.load_env(path)
    report.ok(f"프로필 `{env.get('name')}` sha256 `{hashlib.sha256(path.read_bytes()).hexdigest()[:16]}`: {env.get('note', '')}")
    masks = env.get("affinity") or {}
    report.ok(f"우선순위 `{env.get('priority') or '바꾸지 않음'}`, 친화도 " + ", ".join(f"{name} `{mask:#08x}`" for name, mask in masks.items())
              + f", -corelimit `{env.get('core_limit') or '없음'}`, 고정 프레임(프로필) `{bool(env.get('fixed_frame'))}`")
    for text in rc.env_problems(env, placement.logical_processors()):
        report.block(f"프로필: {text}")
    host, client = build_commands(LaunchConfig(run_id="precheck", **rc.env_launch(env)), RUNS / "precheck")
    extra = [arg for arg in host + client if arg.startswith(("-corelimit", "-TaskGraph", "-ini:Engine"))]
    report.ok(f"명령줄에 더해지는 인자: {sorted(set(extra)) or '없음'}")
    checks, lists = env.get("checks") or {}, rc.load_lists()
    snap = envcheck.snapshot()
    report.ok(f"AC {snap['ac']}, 전원 구성표 `{snap['scheme']}`, 전원 모드 `{snap['overlay']}`, 게임 모드 `{snap['game_mode']}`")
    for text in envcheck.fatal(snap, checks):
        report.block(f"PC 상태: {text}")
    found = envcheck.forbidden(snap, checks, lists)
    (report.block if found else report.ok)(f"금지 프로세스(목록 {checks.get('stop')}): {envcheck.describe(found) or '없음'}")
    warned = envcheck.warned(snap, checks, lists)
    (report.warn if warned else report.ok)(f"경고 프로세스: {envcheck.describe(warned) or '없음'}")


def check_tests(report: Report) -> None:
    report.head("5. 코드 시험")
    done = subprocess.run([sys.executable, "-m", "pytest", "analysis/tests", "-q"], cwd=REPO, capture_output=True,
                          encoding="utf-8", errors="replace")
    last = (done.stdout.strip().splitlines() or ["(출력 없음)"])[-1]
    (report.ok if done.returncode == 0 else report.block)(f"`pytest analysis/tests -q`: {last}")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", default="main")
    parser.add_argument("--resume", action="store_true", help="이어 하기 전 점검. plan.json이 있어도 막지 않는다")
    parser.add_argument("--pytest", action="store_true", help="analysis/tests를 돌려 결과 줄을 남긴다")
    parser.add_argument("--gap-seconds", type=float, default=5)
    parser.add_argument("--min-free-gb", type=float, default=5)
    parser.add_argument("--min-system-free-gb", type=float, default=1)
    parser.add_argument("--env", type=Path, help="S12 실행 환경 프로필(envs/*.yaml). 주면 6절에서 프로필과 PC 상태를 본다")
    args = parser.parse_args()
    report = Report()
    report.lines = [f"# 사전 점검 `{args.prefix}`", "", f"{datetime.datetime.now().astimezone():%Y-%m-%d %H:%M:%S %z}. `tools/s10_precheck.py`가 읽기만 해서 냈다."]
    check_git(report)
    check_build(report)
    check_conditions(report, args.prefix, args.gap_seconds)
    check_environment(report, args.prefix, args)
    if args.env:
        check_s12_env(report, args.env)
    if args.pytest:
        check_tests(report)
    report.lines += ["", f"**{'점검 통과' if not report.blocking else '점검 불통과'}**: 막는 항목 {len(report.blocking)}, 경고 {len(report.warnings)}", ""]
    text = "\n".join(report.lines)
    (RUNS / f"{args.prefix}_precheck.md").write_text(text, encoding="utf-8")
    print(text)
    return 1 if report.blocking else 0


if __name__ == "__main__":
    sys.exit(main())
