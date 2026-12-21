"""리슨 서버와 클라이언트를 별도 UnrealEditor.exe -game 프로세스로 띄운다. S6 조건 실행기의 바탕이다."""
import csv
import ctypes
import datetime
import hashlib
import json
import re
import subprocess
import time
from ctypes import wintypes
from dataclasses import asdict, dataclass, field
from pathlib import Path

from cmclab import envcheck, placement
from cmclab.procs import describe, engine_processes

REPO = Path(__file__).resolve().parents[2]
PROJECT = REPO / "CmcLab.uproject"
PROJECT_DLL = REPO / "Binaries" / "Win64" / "UnrealEditor-CmcLab.dll"
SOURCE_DIR = REPO / "Source"
RUNS = REPO / "Runs"
ENGINE = Path(r"D:\UE_5.5\Engine")
EDITOR_EXE = ENGINE / "Binaries" / "Win64" / "UnrealEditor.exe"
BUILD_VERSION = ENGINE / "Build" / "Build.version"
DEFAULT_MAP = "/Game/CmcLab/Maps/Flat"
CONNECT_ADDRESS = "127.0.0.1"
# 측정 결과에 영향을 주는 경로만 본다. docs의 작업 중 파일은 코드 상태가 아니다.
CODE_PATHS = ("Source", "Config", "Content", "Inputs", "tools", "conditions", "conditions_cmp", "envs", "CmcLab.uproject")

# 주 모니터(1920×1080, RTX 4060)에 겹치지 않게 둔다.
RES = (960, 720)
# -WinX, -WinY는 제목 줄을 뺀 창 안쪽의 위치다. 제목 줄(31 px)이 화면 안에 들어오게 한다.
HOST_WINDOW, HOST_CONSOLE = (0, 31), (0, 760)
CLIENT_WINDOW, CLIENT_CONSOLE = (960, 31), (960, 760)

LISTEN_LINE = re.compile(r"IpNetDriver listening on port (\d+)")
WELCOME_LINE = re.compile(r"Welcomed by server \(Level: (.*), Game: (.*)\)")
JOIN_LINE = re.compile(r"Join succeeded: (.+)")
FAILURE_LINE = re.compile(r"BroadcastNetworkFailure|TravelFailure:|NetworkFailure:|Failed to enter"
                          r"|failed to Listen|Failed to listen|Critical error")

# 값 조회. 콘솔 변수는 이름만 주면 값을 로그에 찍는다(ConsoleManager.cpp:2883).
COMMON_QUERIES = ["t.MaxFPS", "r.VSync", "r.SetRes", "t.IdleWhenNotForeground",
                  "net.Iris.UseIrisReplication", "r.RayTracing", "r.DynamicGlobalIlluminationMethod",
                  "r.ReflectionMethod", "r.Shadow.Virtual.Enable", "r.GenerateMeshDistanceFields"]
HOST_QUERIES = ["getall GameEngine bDisableAILogging",
                "getall GameEngine NetClientTicksPerSecond",
                "getall IpNetDriver MaxClientRate",
                "getall GameNetworkManager MAXPOSITIONERRORSQUARED SHOWDEFAULTS",
                "getall StaticMeshComponent Mobility",
                "getall StaticMeshComponent RelativeScale3D"]
# 호스트에 폰이 없어 시작 때 CMC와 캡슐 인스턴스가 없다. 그 값은 host_run_info.csv로 읽는다.

POLL_S = 0.25
STOP_GRACE_S = 15
EXIT_MARGIN_S = 120      # warmup + trial 뒤 저장과 종료를 기다리는 상한
PEER_GRACE_S = 15        # 한쪽이 실패로 끝난 뒤 다른 쪽을 기다리는 상한
TABLES = ("frame", "net", "event", "run_info")
ENGINE_LOG_EXEC = "p.NetShowCorrections 1"
ENGINE_LOG_CATEGORY = "LogNetPlayerMovement Verbose"
CMC_CLASS = "CmcLabCharacterMovementComponent"
BASELINE_CLASS = "CmcLabBaselinePawn"
# 기준 폰 회차에 있어야 할 표. S3 표는 등록하지 않으므로 보지 않는다.
BASELINE_TABLES = ("client_cli_pose", "client_base_cli_send", "host_base_srv_apply", "client_base_cli_recv")
GAME_WINDOW_CLASS = "UnrealWindow"   # WindowsWindow.cpp:37
FRONT_WARMUP_SHARE = 0.6             # 준비 구간의 이 비율까지만 창을 앞으로 가져온다. 시행 안에는 건드리지 않는다.
# 측정에 쓰면 안 되는 인자. 하나라도 있으면 manifest kind가 check다.
CHECK_ONLY_MARKS = ("p.NetForce", "TestInputPeriodSeconds")
# S12: 코어 수 로그(main은 Cores=16). -corelimit가 걸렸는지 본다.
CORES_LINE = re.compile(r"LogInit: CPU Page size=\d+, Cores=(\d+)")
FIXED_FRAME_INI = "-ini:Engine:[/Script/Engine.Engine]:"


@dataclass
class LaunchConfig:
    rtt_ms: int = 0
    loss_pct: int = 0
    host_fps: int = 60
    client_fps: int = 60
    map: str = DEFAULT_MAP
    run_id: str = ""
    trial_seconds: float = 30
    warmup_seconds: float = 5
    mpes: float | None = None
    adj_interval: float | None = None
    engine_logs: bool = False
    no_instrument: bool = False
    inject_mode: str = "None"
    inject_delta: float | None = None
    inject_start: float | None = None
    inject_duration: float | None = None
    inject_period: float | None = None
    inject_count: int | None = None
    input_file: str = ""
    record: bool = False
    check_run: bool = False
    pawn_type: str = "character"
    foreground: bool = True
    extra_host_args: list[str] = field(default_factory=list)
    extra_client_args: list[str] = field(default_factory=list)
    log_cmds: str = ""
    startup_timeout_s: float = 300
    join_timeout_s: float = 120
    pin_qos: bool = True
    # S12 실행 환경(envs/*.yaml, docs/plans/S12_env_recheck.md). 기본값이면 S10과 같은 명령줄·같은 생성 방식이다.
    priority: str = ""            # "", "normal", "high". REALTIME 금지
    host_affinity: int = 0        # 0이면 바꾸지 않는다
    client_affinity: int = 0
    core_limit: int = 0           # 0보다 크면 두 프로세스에 -corelimit=N
    fixed_frame: bool = False     # 참이면 호스트에만 bUseFixedFrameRate, FixedFrameRate=host_fps(변경 1)
    process_snapshot: bool = False  # 참이면 접속 뒤(시행 전) 프로세스 목록을 manifest에 남긴다(새로 뜬 금지 프로세스 판단용)
    dry_run: bool = False


class LaunchError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code


def one_way_lag_ms(rtt_ms: int) -> int:
    """왕복 R을 서버와 클라이언트의 편도 R/2씩으로 나눈다. 홀수는 거부한다."""
    if rtt_ms < 0 or rtt_ms % 2:
        raise LaunchError("bad_rtt", f"--rtt-ms must be a non-negative even number, got {rtt_ms}")
    return rtt_ms // 2


def map_loaded_line(map_path: str) -> re.Pattern:
    """맵 로드가 끝날 때 찍히는 줄(UnrealEngine.cpp:16045). 클라이언트는 이 뒤에 NMT_Join을 보낸다."""
    return re.compile(rf"Took [\d.]+ seconds to LoadMap\({re.escape(map_path)}\)")


def _split_merged(extras: list[str]) -> tuple[list[str], list[str], list[str]]:
    """-ExecCmds와 -LogCmds를 뽑아 낸다. 실행기가 하나로 합친다."""
    execs, logs, rest = [], [], []
    for arg in extras:
        lower = arg.lower()
        if lower.startswith("-execcmds="):
            execs.append(arg.split("=", 1)[1])
        elif lower.startswith("-logcmds="):
            logs.append(arg.split("=", 1)[1])
        else:
            rest.append(arg)
    return execs, logs, rest


def _lab_args(cfg: LaunchConfig) -> list[str]:
    args = [f"-CmcLab.RunId={cfg.run_id}", f"-CmcLab.TrialSeconds={cfg.trial_seconds}",
            f"-CmcLab.WarmupSeconds={cfg.warmup_seconds}"]
    if cfg.adj_interval is not None:
        args.append(f"-CmcLab.AdjustmentIntervalOverride={cfg.adj_interval}")
    if cfg.mpes is not None:
        args.append(f"-ini:Game:[/Script/Engine.GameNetworkManager]:MAXPOSITIONERRORSQUARED={cfg.mpes}")
    if cfg.no_instrument:
        args.append("-CmcLab.InstrumentEnabled=0")
    if cfg.inject_mode != "None":
        args.append(f"-CmcLab.InjectMode={cfg.inject_mode}")
        for key, value in (("InjectDeltaSpeed", cfg.inject_delta), ("InjectStartSeconds", cfg.inject_start),
                           ("InjectDurationSeconds", cfg.inject_duration), ("InjectPeriodSeconds", cfg.inject_period),
                           ("InjectCount", cfg.inject_count)):
            if value is not None:
                args.append(f"-CmcLab.{key}={value}")
    if cfg.input_file:
        args.append(f"-CmcLab.InputFile={cfg.input_file}")
    if cfg.record:
        args.append("-CmcLab.RecordEnabled=1")
    if cfg.pawn_type == "baseline":
        args.append("-CmcLab.PawnType=Baseline")
    return args


def _is_check(cfg: LaunchConfig) -> bool:
    extras = cfg.extra_host_args + cfg.extra_client_args
    return cfg.check_run or cfg.engine_logs or any(mark in arg for arg in extras for mark in CHECK_ONLY_MARKS)


def _process_args(cfg: LaunchConfig, log_path: Path, window: tuple, console: tuple,
                  loss_pct: int, fps: int, queries: list[str], extras: list[str], fixed: bool = False,
                  static_workers: bool = False) -> list[str]:
    extra_exec, extra_logs, rest = _split_merged(extras)
    exec_cmds = [f"t.MaxFPS {fps}", "r.VSync 0", *queries, *extra_exec]
    log_cmds = [*([cfg.log_cmds] if cfg.log_cmds else []), *extra_logs]
    if cfg.engine_logs:
        exec_cmds.append(ENGINE_LOG_EXEC)
        log_cmds.append(ENGINE_LOG_CATEGORY)
    args = ["-game", "-windowed",
            f"-ResX={RES[0]}", f"-ResY={RES[1]}", f"-WinX={window[0]}", f"-WinY={window[1]}",
            "-log", f"-ConsoleX={console[0]}", f"-ConsoleY={console[1]}",
            f"-abslog={log_path.as_posix()}", "-nosound", "-unattended", "-nosplash", "-noailogging",
            f"-PktLag={one_way_lag_ms(cfg.rtt_ms)}", f"-PktLoss={loss_pct}",
            f"-ExecCmds={', '.join(exec_cmds)}", *_lab_args(cfg)]
    if log_cmds:
        args.append(f"-LogCmds={', '.join(log_cmds)}")
    # S12: 켤 때만 붙는다. 끄면 S10과 글자까지 같은 명령줄이다(analysis/tests/test_s12_env.py).
    if cfg.core_limit:
        args.append(f"-corelimit={cfg.core_limit}")
    if static_workers:
        # 작업 스레드를 시작 때 모두 만든다(Scheduler.cpp:88-91, 191). 나중에 생긴 스레드가 시스템 전체 친화도를 걸어
        # 마스크 밖으로 나가는 것을 막는다(HAL/Thread.cpp:33, 계획 변경 3).
        args.append("-TaskGraphUseDynamicThreadCreation=0")
    if fixed:
        args += [f"{FIXED_FRAME_INI}bUseFixedFrameRate=True", f"{FIXED_FRAME_INI}FixedFrameRate={fps}"]
    return args + rest


def build_commands(cfg: LaunchConfig, run_dir: Path) -> tuple[list[str], list[str]]:
    host = [str(EDITOR_EXE), str(PROJECT), f"{cfg.map}?listen",
            *_process_args(cfg, run_dir / "host.log", HOST_WINDOW, HOST_CONSOLE, 0, cfg.host_fps,
                           COMMON_QUERIES + HOST_QUERIES, cfg.extra_host_args, fixed=cfg.fixed_frame,
                           static_workers=bool(cfg.host_affinity))]
    client = [str(EDITOR_EXE), str(PROJECT), CONNECT_ADDRESS,
              *_process_args(cfg, run_dir / "client.log", CLIENT_WINDOW, CLIENT_CONSOLE, cfg.loss_pct,
                             cfg.client_fps, COMMON_QUERIES, cfg.extra_client_args,
                             static_workers=bool(cfg.client_affinity))]
    return host, client


class LogTail:
    """UE가 쓰는 중인 로그를 읽는다. 측정 구간에는 부르지 않는다."""

    def __init__(self, path: Path):
        self.path = path
        self._offset = 0
        self._text = ""

    def read(self) -> str:
        if self.path.exists():
            with open(self.path, "rb") as file:
                file.seek(self._offset)
                chunk = file.read()
            self._offset += len(chunk)
            self._text += chunk.decode("utf-8", "replace")
        return self._text


@dataclass
class _Proc:
    name: str
    popen: subprocess.Popen
    tail: LogTail


class _PowerThrottlingState(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]


_PROCESS_POWER_THROTTLING = 4            # processthreadsapi.h:1149-1154
_THROTTLING_CURRENT_VERSION = 1          # :1214
_THROTTLE_EXECUTION_SPEED = 0x1          # :1216
_THROTTLE_IGNORE_TIMER_RESOLUTION = 0x4  # :1217
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_QPC_OFFSET_S = 16777216.0               # WindowsPlatformTime.h:23-29


def pin_qos(popen: subprocess.Popen) -> dict:
    """포커스와 가림에 상관없이 High QoS와 타이머 해상도를 유지한다. StateMask 0이 끄는 쪽이다."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = wintypes.HANDLE(int(popen._handle))
    mask = _THROTTLE_EXECUTION_SPEED | _THROTTLE_IGNORE_TIMER_RESOLUTION
    state = _PowerThrottlingState(_THROTTLING_CURRENT_VERSION, mask, 0)
    if not kernel32.SetProcessInformation(handle, _PROCESS_POWER_THROTTLING,
                                           ctypes.byref(state), ctypes.sizeof(state)):
        raise ctypes.WinError(ctypes.get_last_error())
    readback = _PowerThrottlingState(_THROTTLING_CURRENT_VERSION, 0, 0)
    if not kernel32.GetProcessInformation(handle, _PROCESS_POWER_THROTTLING,
                                           ctypes.byref(readback), ctypes.sizeof(readback)):
        return {"set": True, "readback_error": ctypes.get_last_error()}
    return {"set": True, "control_mask": readback.ControlMask, "state_mask": readback.StateMask}


def qpc_seconds() -> float:
    """FPlatformTime::Seconds()와 같은 식이다. 같은 PC면 C++ 값과 바로 비교한다."""
    kernel32 = ctypes.WinDLL("kernel32")
    count, frequency = ctypes.c_longlong(), ctypes.c_longlong()
    kernel32.QueryPerformanceCounter(ctypes.byref(count))
    kernel32.QueryPerformanceFrequency(ctypes.byref(frequency))
    return count.value / frequency.value + _QPC_OFFSET_S


def _window_class(hwnd) -> str:
    name = ctypes.create_unicode_buffer(64)
    user32 = ctypes.WinDLL("user32")
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW(hwnd, name, len(name))
    return name.value


def _game_window(pid: int):
    """그 프로세스의 보이는 게임 창. -log 콘솔 창은 클래스가 달라 걸러진다."""
    user32 = ctypes.WinDLL("user32")
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd) and _window_class(hwnd) == GAME_WINDOW_CLASS:
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(visit, 0)
    return found[0] if found else None


def bring_to_front(pid: int) -> dict:
    """앞 창의 입력 스레드에 잠깐 붙어 포그라운드 제한을 넘는다. 키 입력을 만들지 않고 시스템 설정을 바꾸지 않는다."""
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    hwnd = _game_window(pid)
    if not hwnd:
        return {"ok": False, "why": "no_window"}
    front = user32.GetForegroundWindow()
    if front == hwnd:
        return {"ok": True, "why": "already"}
    mine = kernel32.GetCurrentThreadId()
    theirs = user32.GetWindowThreadProcessId(front, None) if front else 0
    attached = bool(theirs) and theirs != mine and bool(user32.AttachThreadInput(mine, theirs, True))
    try:
        user32.BringWindowToTop(hwnd)
        called = bool(user32.SetForegroundWindow(hwnd))
    finally:
        if attached:
            user32.AttachThreadInput(mine, theirs, False)
    return {"ok": user32.GetForegroundWindow() == hwnd, "why": "set", "called": called, "attached": attached}


def foreground_process() -> dict:
    """프로세스 이름, PID, 창 클래스만 읽는다. 창 제목은 읽지 않는다. 클래스로 같은 PID의 콘솔 창과 게임 창을 가른다."""
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    pid = wintypes.DWORD()
    hwnd = user32.GetForegroundWindow()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    name = ""
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if handle:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buffer))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            name = Path(buffer.value).name
        kernel32.CloseHandle(handle)
    return {"pid": pid.value, "name": name, "window_class": _window_class(hwnd) if hwnd else ""}


def check_no_conflict() -> None:
    running = engine_processes()
    if running:
        raise LaunchError("conflict", f"close these processes first: {describe(running)}")


def check_dll_fresh() -> None:
    if not PROJECT_DLL.exists():
        raise LaunchError("dll_missing", "run python tools/build.py first")
    built_at = PROJECT_DLL.stat().st_mtime
    newer = [path for path in SOURCE_DIR.rglob("*")
             if path.suffix in {".h", ".cpp"} and path.stat().st_mtime > built_at]
    if newer:
        raise LaunchError("dll_stale", f"{len(newer)} source files are newer than the DLL, e.g. {newer[0].name}. "
                                       "Run python tools/build.py first")


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=True).stdout.strip()


def _engine_version() -> dict:
    data = json.loads(BUILD_VERSION.read_text(encoding="utf-8"))
    return {"version": f"{data['MajorVersion']}.{data['MinorVersion']}.{data['PatchVersion']}",
            "changelist": data["Changelist"], "branch": data["BranchName"]}


def _input_manifest(cfg: LaunchConfig) -> dict | None:
    """입력 파일의 해시와 머리 주석. 재생한 파일이 무엇인지 회차마다 남긴다."""
    if not cfg.input_file:
        return None
    path = REPO / cfg.input_file
    if not path.is_file():
        raise LaunchError("input_missing", f"{path} does not exist")
    data = path.read_bytes()
    meta = [line[2:] for line in data.decode("utf-8").splitlines() if line.startswith("# ")]
    return {"path": cfg.input_file, "sha256": hashlib.sha256(data).hexdigest(), "meta": meta}


def _make_manifest(cfg: LaunchConfig, host_cmd: list[str], client_cmd: list[str]) -> dict:
    dirty_files = _git("status", "--porcelain", "--", *CODE_PATHS).splitlines()
    return {
        "run_id": cfg.run_id,
        "started_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "args": asdict(cfg),
        "host_cmdline": subprocess.list2cmdline(host_cmd),
        "client_cmdline": subprocess.list2cmdline(client_cmd),
        "git": {"commit": _git("rev-parse", "HEAD"), "dirty": bool(dirty_files), "dirty_files": dirty_files},
        "predict": "baseline" if cfg.pawn_type == "baseline" else "cmc",
        "input_file": _input_manifest(cfg),
        "engine": _engine_version(),
        "project_dll": {"sha256": hashlib.sha256(PROJECT_DLL.read_bytes()).hexdigest(),
                        "modified_at": datetime.datetime.fromtimestamp(PROJECT_DLL.stat().st_mtime)
                                       .astimezone().isoformat(timespec="seconds")},
        "pids": {}, "qos": {}, "stages_s": {}, "stopped": {}, "placement": {}, "threads": {},
        "result": "interrupted",
    }


def _write_manifest(run_dir: Path, manifest: dict) -> None:
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")


def placed(cfg: LaunchConfig) -> bool:
    return bool(cfg.priority or cfg.host_affinity or cfg.client_affinity)


def creation_flags(cfg: LaunchConfig) -> int:
    """S12 옵션이 없으면 0(S10과 같다). 있으면 멈춘 채 만들고 우선순위 클래스를 처음부터 건다."""
    return placement.creation_flags(cfg.priority or "normal") if placed(cfg) else 0


def mask_of(cfg: LaunchConfig, name: str) -> int:
    return cfg.host_affinity if name == "host" else cfg.client_affinity


def _handle(popen: subprocess.Popen):
    return wintypes.HANDLE(int(popen._handle))


def _start(name: str, cmd: list[str], log_path: Path, cfg: LaunchConfig, manifest: dict) -> _Proc:
    flags = creation_flags(cfg)
    popen = subprocess.Popen(cmd, cwd=REPO, stdin=subprocess.DEVNULL, creationflags=flags)
    manifest["pids"][name] = popen.pid
    try:
        if flags:
            # 깨우기 전: 친화도와 QoS를 건다. 우선순위는 생성 플래그로 이미 걸렸다.
            manifest["placement"][name] = placement.apply_mask(_handle(popen), mask_of(cfg, name))
        manifest["qos"][name] = pin_qos(popen) if cfg.pin_qos else {"set": False}
    except OSError as error:
        raise LaunchError("placement_failed", f"{name}: {error}") from error
    finally:
        if flags:
            manifest["placement"].setdefault(name, {})["resumed_threads"] = placement.resume(popen.pid)
    return _Proc(name, popen, LogTail(log_path))


def _after_join(procs: list[_Proc], cfg: LaunchConfig, manifest: dict) -> None:
    """접속 뒤·시행 전(준비 구간). 우선순위·친화도를 다시 읽고 스레드 친화도를 본다. 프로세스 목록을 남긴다."""
    if placed(cfg):
        try:
            manifest["threads"] = {proc.name: placement.check_threads(_handle(proc.popen), proc.popen.pid,
                                                                      mask_of(cfg, proc.name) or 0xFFFFFFFF)
                                   for proc in procs}
        except OSError as error:
            raise LaunchError("placement_failed", f"after join: {error}") from error
    if cfg.process_snapshot:
        manifest["procs_joined"] = {"at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                                    "processes": envcheck.processes()}


def _wait_for(target: _Proc, pattern: re.Pattern, timeout_s: float, procs: list[_Proc]) -> re.Match:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if match := pattern.search(target.tail.read()):
            return match
        for proc in procs:
            if proc.popen.poll() is not None:
                raise LaunchError(f"{proc.name}_exited", f"exit code {proc.popen.returncode}")
            if failure := FAILURE_LINE.search(proc.tail.read()):
                raise LaunchError(f"{proc.name}_net_failure", failure.group(0))
        time.sleep(POLL_S)
    raise LaunchError("timeout", f"'{pattern.pattern}' not in {target.tail.path.name} within {timeout_s} s")


def _watch_threads(procs: list[_Proc], cfg: LaunchConfig, watch: dict) -> None:
    """S12 변경 3: 1초마다 스레드 친화도를 메모리에서만 본다(실행기는 E코어). 마스크 밖 스레드가 있으면 프로세스 친화도를
    다시 걸고 시각(qpc)과 수를 남긴다. 시행 구간 안이었는지는 회차 뒤에 _placement_problems가 본다."""
    for proc in procs:
        mask = mask_of(cfg, proc.name)
        if not mask or proc.popen.poll() is not None:
            continue
        try:
            found = placement.thread_masks(proc.popen.pid)
            count = placement.outside(found, mask)
            entry = watch.setdefault(proc.name, {"samples": 0, "max_threads": 0, "escapes": []})
            entry["samples"] += 1
            entry["max_threads"] = max(entry["max_threads"], found["threads"])
            if count:
                placement.apply_mask(_handle(proc.popen), mask)
                entry["escapes"].append({"qpc_s": qpc_seconds(), "outside": count, "masks": found["masks"]})
        except OSError as error:  # 끝나는 중인 프로세스
            watch.setdefault(proc.name, {}).setdefault("errors", []).append(str(error))


def _wait_exit(procs: list[_Proc], cfg: LaunchConfig, samples: list[dict], front: dict | None,
               watch: dict | None = None) -> None:
    """측정 구간. 로그를 읽지 않는다. 포그라운드 표본(과 S12 스레드 친화도)만 메모리에 쌓는다. 시간을 넘기면 LaunchError."""
    deadline = time.monotonic() + cfg.warmup_seconds + cfg.trial_seconds + EXIT_MARGIN_S
    front_until = time.monotonic() + cfg.warmup_seconds * FRONT_WARMUP_SHARE
    while time.monotonic() < deadline:
        if watch is not None:
            _watch_threads(procs, cfg, watch)
        if front is not None and time.monotonic() < front_until:
            # 성공해도 멈추지 않는다. 시행 전에 다른 창이 다시 앞으로 올 수 있다.
            result = bring_to_front(procs[1].popen.pid)
            front.update(result, checks=front.get("checks", 0) + 1, at_qpc_s=qpc_seconds(),
                         taken_back=front.get("taken_back", 0) + (result["why"] == "set" and result["ok"]))
        samples.append({"qpc_s": qpc_seconds(), **foreground_process()})
        codes = [proc.popen.poll() for proc in procs]
        if all(code is not None for code in codes):
            return
        if any(code not in (None, 0) for code in codes):
            deadline = min(deadline, time.monotonic() + PEER_GRACE_S)
        time.sleep(1)
    raise LaunchError("exit_timeout", "processes did not exit by themselves")


def _read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def _trial_summary(run_dir: Path, samples: list[dict], pids: dict) -> tuple[dict, dict]:
    events = {row["event"]: row for row in _read_rows(run_dir / "host_event.csv")}
    start, end = events.get("trial_start_send"), events.get("trial_end_send")
    if not start or not end:
        return {}, {}
    start_q, end_q = float(start["qpc_s"]), float(end["qpc_s"])
    trial = {"start_qpc_s": start_q, "end_qpc_s": end_q,
             "start_world_s": float(start["world_s"]), "end_world_s": float(end["world_s"])}
    roles = {pid: name for name, pid in pids.items()}
    inside = [{**sample, "role": roles.get(sample["pid"], "other")} for sample in samples
              if start_q <= sample["qpc_s"] <= end_q]
    foreground = {"start": inside[0] if inside else None, "end": inside[-1] if inside else None,
                  "during": sorted({(sample["name"], sample["role"]) for sample in inside}),
                  "samples": len(inside),
                  "client_samples": sum(sample["role"] == "client" for sample in inside),
                  "client_game_samples": sum(sample["role"] == "client" and sample["window_class"] == GAME_WINDOW_CLASS
                                             for sample in inside),
                  "sample_rows": inside}
    return trial, foreground


def _start_problem(name: str, row: dict) -> str:
    settings = dict(item.split("=", 1) for item in row["settings"].split(";") if "=" in item)
    tolerance = float(settings["StartSpotToleranceCm"])
    for axis, key in (("x", "StartSpotX"), ("y", "StartSpotY")):
        if abs(float(row[f"pawn_loc_{axis}"]) - float(settings[key])) > tolerance:
            return f"{name}_start_{axis}={row[f'pawn_loc_{axis}']}"
    return ""


def _judge(run_dir: Path, cfg: LaunchConfig, stopped: dict) -> list[str]:
    """성공이면 빈 목록이다. 종료 코드, FLUSH_OK, 행 수, 요청 값이 실제로 들어갔는지 본다."""
    problems = []
    for name in ("host", "client"):
        code = stopped.get(name, {}).get("code")
        if code != 0:
            problems.append(f"{name}_exit_code={code}")
        if not (run_dir / f"{name}_FLUSH_OK").exists():
            problems.append(f"{name}_no_flush_ok")
        for table in TABLES:
            if not _read_rows(run_dir / f"{name}_{table}.csv"):
                problems.append(f"{name}_{table}_empty")
        name_info = _read_rows(run_dir / f"{name}_run_info.csv")
        if name_info and cfg.pawn_type == "character" and name_info[0]["cmc_class"] != CMC_CLASS:
            problems.append(f"{name}_cmc_class={name_info[0]['cmc_class']}")
        if name_info and cfg.pawn_type == "baseline" and name_info[0]["pawn_class"] != BASELINE_CLASS:
            problems.append(f"{name}_pawn_class={name_info[0]['pawn_class']}")
        if name_info and (problem := _start_problem(name, name_info[0])):
            problems.append(problem)
    info = _read_rows(run_dir / "host_run_info.csv")
    if info:
        row = info[0]
        if cfg.mpes is not None and abs(float(row["mpes_cm2"]) - cfg.mpes) > 1e-4:
            problems.append(f"mpes_mismatch={row['mpes_cm2']}")
        if cfg.adj_interval is not None and abs(float(row["adj_interval_s"]) - cfg.adj_interval) > 1e-4:
            problems.append(f"adj_interval_mismatch={row['adj_interval_s']}")
        if float(row["max_fps"]) != cfg.host_fps:
            problems.append(f"host_max_fps={row['max_fps']}")
        if row["local_has_pawn"] != "0":
            problems.append(f"host_has_pawn={row['local_pawn']}")
    expected = {"None": 0, "Sustained": 1, "Pulse": 2 * (cfg.inject_count or 0)}[cfg.inject_mode]
    injected = _read_rows(run_dir / "host_srv_inject.csv")
    if info and len(injected) != expected:
        problems.append(f"inject_rows={len(injected)}")
    if cfg.input_file and info:
        played = _read_rows(run_dir / "client_cli_input.csv")
        if not played:
            problems.append("cli_input_empty")
        leaks = sum(row["input_leak"] == "1" for row in played)
        if leaks:
            problems.append(f"input_leak={leaks}")
    if cfg.pawn_type == "baseline" and not cfg.no_instrument and info:
        problems += [f"{table}_empty" for table in BASELINE_TABLES if not _read_rows(run_dir / f"{table}.csv")]
    return problems


def _placement_problems(cfg: LaunchConfig, manifest: dict) -> list[str]:
    """S12: 생성 때와 접속 뒤에 다시 읽은 우선순위·프로세스 마스크, 깨운 스레드 수, 마스크 밖 스레드(다시 건 뒤)."""
    if not placed(cfg):
        return []
    want, problems = placement.PRIORITY_CLASSES[cfg.priority or "normal"], []
    for name in ("host", "client"):
        if name not in manifest["pids"]:
            continue  # 띄우기 전에 끝난 회차는 다른 문제로 이미 실패다
        created = manifest["placement"].get(name) or {}
        threads = manifest["threads"].get(name)
        mask = mask_of(cfg, name)
        checks = [("create", created)] + ([("joined", threads.get("readback_reapplied") or threads["readback"])] if threads else [])
        for label, value in checks:
            if value.get("priority_class") != want:
                problems.append(f"{name}_priority_{label}={value.get('priority_class')}")
            if mask and value.get("process_mask") != mask:
                problems.append(f"{name}_affinity_{label}={value.get('process_mask')}")
        if created.get("resumed_threads", 0) < 1:
            problems.append(f"{name}_not_resumed")
        if threads and threads["outside_after"]:
            problems.append(f"{name}_threads_outside={threads['outside_after']}")
        # 시행 중에 마스크 밖으로 나간 스레드(1초 안에 다시 걸었다). 고칠 수 있었던 것이라 다시 측정 사유다(변경 3).
        trial = manifest.get("trial") or {}
        escapes = ((manifest.get("thread_watch") or {}).get(name) or {}).get("escapes", [])
        inside = [item for item in escapes if trial and trial["start_qpc_s"] <= item["qpc_s"] <= trial["end_qpc_s"]]
        if inside:
            problems.append(f"{name}_threads_escaped_in_trial={sum(item['outside'] for item in inside)}")
    return problems


def _cores_problems(run_dir: Path, cfg: LaunchConfig) -> list[str]:
    """S12: -corelimit가 걸렸는지 로그 Cores=로 본다."""
    problems = []
    for name in ("host", "client") if cfg.core_limit else ():
        path = run_dir / f"{name}.log"
        found = CORES_LINE.search(path.read_text(encoding="utf-8-sig", errors="replace")) if path.exists() else None
        if not found or int(found[1]) != cfg.core_limit:
            problems.append(f"{name}_cores={found[1] if found else 'none'}")
    return problems


def _stop(popen: subprocess.Popen) -> dict:
    """스스로 끝나지 못한 프로세스만 닫는다. WM_CLOSE로 닫고 안 닫히면 강제 종료한다."""
    if popen.poll() is not None:
        return {"method": "already_exited", "code": popen.returncode}
    subprocess.run(["taskkill", "/PID", str(popen.pid)], capture_output=True)
    try:
        return {"method": "wm_close", "code": popen.wait(STOP_GRACE_S)}
    except subprocess.TimeoutExpired:
        popen.kill()
        return {"method": "killed", "code": popen.wait()}


def run_pair(cfg: LaunchConfig) -> int:
    run_dir = RUNS / cfg.run_id
    try:
        host_cmd, client_cmd = build_commands(cfg, run_dir)
        print("HOST:  ", subprocess.list2cmdline(host_cmd), flush=True)
        print("CLIENT:", subprocess.list2cmdline(client_cmd), flush=True)
        if cfg.dry_run:
            return 0
        check_no_conflict()
        _input_manifest(cfg)
        check_dll_fresh()
        if run_dir.exists():
            raise LaunchError("run_exists", f"{run_dir} already exists")
    except LaunchError as error:
        print(f"REFUSED {error}", flush=True)
        return 1

    run_dir.mkdir(parents=True)
    manifest = _make_manifest(cfg, host_cmd, client_cmd)
    _write_manifest(run_dir, manifest)
    loaded_line = map_loaded_line(cfg.map)
    procs: list[_Proc] = []
    samples: list[dict] = []
    launch_error = ""
    started = time.monotonic()

    def stage(name: str) -> None:
        manifest["stages_s"][name] = round(time.monotonic() - started, 2)
        print(f"{name}: {manifest['stages_s'][name]} s", flush=True)

    try:
        procs.append(_start("host", host_cmd, run_dir / "host.log", cfg, manifest))
        _wait_for(procs[0], LISTEN_LINE, cfg.startup_timeout_s, procs)
        stage("host_listening")
        _wait_for(procs[0], loaded_line, cfg.startup_timeout_s, procs)
        stage("host_map_loaded")
        procs.append(_start("client", client_cmd, run_dir / "client.log", cfg, manifest))
        _wait_for(procs[1], WELCOME_LINE, cfg.join_timeout_s, procs)
        stage("client_welcomed")
        _wait_for(procs[1], loaded_line, cfg.join_timeout_s, procs)
        stage("client_map_loaded")
        _wait_for(procs[0], JOIN_LINE, cfg.join_timeout_s, procs)
        stage("host_joined")
        _after_join(procs, cfg, manifest)
        front = {} if cfg.foreground else None
        manifest["foreground_grab"] = front
        watch = manifest.setdefault("thread_watch", {}) if (cfg.host_affinity or cfg.client_affinity) else None
        _wait_exit(procs, cfg, samples, front, watch)
        stage("processes_exited")
    except LaunchError as error:
        manifest["detail"] = str(error)
        launch_error = error.code
    finally:
        manifest["stopped"] = {proc.name: _stop(proc.popen) for proc in reversed(procs)}
        manifest["trial"], manifest["foreground"] = _trial_summary(run_dir, samples, manifest["pids"])
        manifest["kind"] = "record" if cfg.record else "check" if _is_check(cfg) else "measure"
        problems = ([launch_error] if launch_error else []) + _judge(run_dir, cfg, manifest["stopped"])
        problems += _placement_problems(cfg, manifest) + _cores_problems(run_dir, cfg)
        manifest["problems"] = problems
        manifest["result"] = problems[0] if problems else "ok"
        _write_manifest(run_dir, manifest)
    print(f"RESULT {manifest['result']} {manifest.get('detail', '')} {problems} ({run_dir / 'manifest.json'})", flush=True)
    return 0 if manifest["result"] == "ok" else 1
