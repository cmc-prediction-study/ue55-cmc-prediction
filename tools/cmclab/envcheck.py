"""S12: 회차 전후 PC 상태를 읽는다(읽기만). 창 제목은 읽지 않고 프로세스 이름만 본다.
무인 측정 규칙(docs/plans/S12_env_recheck.md 변경 1-2): AC·전원·게임 모드가 다르면 멈출 이유, 금지 프로세스는 기록(새로 뜬 것만
그 회차를 다시 측정). 판정은 run_conditions.py가 한다."""
import ctypes
import datetime
import re
import uuid
import winreg
from ctypes import wintypes

OVERLAYS = {"00000000-0000-0000-0000-000000000000": "balanced",
            "ded574b5-45a0-4f42-8737-46345c09c238": "best_performance",
            "961cc777-2547-4f9d-8174-7d86181b8a7a": "best_efficiency"}
GAMEBAR = r"Software\Microsoft\GameBar"
POWER_SCHEMES = r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes"
_TH32CS_SNAPPROCESS = 0x00000002
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_INVALID_HANDLE = wintypes.HANDLE(-1).value


class _Guid(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


class _PowerStatus(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]


class _ProcessEntry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260)]


def _guid_text(guid: _Guid) -> str:
    return str(uuid.UUID(bytes_le=bytes(guid)))


def ac_online() -> bool | None:
    status = _PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return None
    return {1: True, 0: False}.get(status.ACLineStatus)


def power_scheme() -> str:
    powrprof, pointer = ctypes.windll.powrprof, ctypes.POINTER(_Guid)()
    if powrprof.PowerGetActiveScheme(None, ctypes.byref(pointer)) != 0:
        return "unknown"
    try:
        return _guid_text(pointer.contents)
    finally:
        ctypes.windll.kernel32.LocalFree(pointer)


def power_overlay() -> str:
    """Windows 전원 모드(균형/최고 성능/최고 효율). API가 없으면 레지스트리의 AC 값(빈 값 = 균형)."""
    guid = _Guid()
    try:
        if ctypes.windll.powrprof.PowerGetEffectiveOverlayScheme(ctypes.byref(guid)) == 0:
            text = _guid_text(guid)
            return OVERLAYS.get(text, text)
    except AttributeError:
        pass
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, POWER_SCHEMES) as key:
            text = winreg.QueryValueEx(key, "ActiveOverlayAcPowerScheme")[0] or "00000000-0000-0000-0000-000000000000"
    except OSError:
        return "unknown"
    return OVERLAYS.get(text.lower(), text)


def game_mode() -> str:
    """AutoGameModeEnabled: 0 → off, 1 → on, 없음 → on(default). Windows 기본값은 켬이다[추론]."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GAMEBAR) as key:
            value = winreg.QueryValueEx(key, "AutoGameModeEnabled")[0]
    except OSError:
        return "on(default)"
    return "off" if value == 0 else "on"


def _created_at(pid: int) -> str:
    """프로세스 시작 시각(지역 시각). 읽지 못하면 빈 문자열."""
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(wintypes.HANDLE(handle), *[ctypes.byref(item) for item in times]):
            return ""
        ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        moment = datetime.datetime(1601, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(microseconds=ticks // 10)
        return moment.astimezone().isoformat(timespec="seconds")
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(handle))


def processes() -> list[dict]:
    """모든 프로세스의 pid, 부모 pid, 이미지 이름(.exe 뺌). Toolhelp32."""
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE:
        raise ctypes.WinError()
    entry, out = _ProcessEntry(), []
    entry.dwSize = ctypes.sizeof(entry)
    try:
        ok = kernel32.Process32FirstW(wintypes.HANDLE(snap), ctypes.byref(entry))
        while ok:
            name = entry.szExeFile
            out.append({"pid": entry.th32ProcessID, "ppid": entry.th32ParentProcessID,
                        "name": name[:-4] if name.lower().endswith(".exe") else name})
            ok = kernel32.Process32NextW(wintypes.HANDLE(snap), ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(snap))
    return out


def snapshot() -> dict:
    return {"at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "ac": ac_online(),
            "scheme": power_scheme(), "overlay": power_overlay(), "game_mode": game_mode(), "processes": processes()}


def _pattern(groups: list[str], lists: dict) -> re.Pattern | None:
    items = [item for group in groups for item in lists[group]]
    return re.compile("|".join(f"(?:{item})" for item in items), re.I) if items else None


def matches(procs: list[dict], groups: list[str], lists: dict) -> list[dict]:
    """목록에 걸리는 프로세스. msedgewebview2 같은 것은 부모 이름을 붙인다."""
    pattern = _pattern(groups, lists)
    if pattern is None:
        return []
    names = {proc["pid"]: proc["name"] for proc in procs}
    return [proc | {"parent": names.get(proc["ppid"], "?")} for proc in procs if pattern.fullmatch(proc["name"])]


def describe(found: list[dict], with_time: bool = False) -> str:
    parts = []
    for proc in sorted(found, key=lambda item: (item["name"].lower(), item["pid"])):
        text = f"{proc['name']}({proc['pid']}"
        if proc["name"].lower() == "msedgewebview2":
            text += f", 부모 {proc['parent']}"
        if with_time and (created := _created_at(proc["pid"])):
            text += f", 시작 {created[11:19]}"
        parts.append(text + ")")
    return ", ".join(parts)


def fatal(snap: dict, checks: dict) -> list[str]:
    """실행기가 고칠 수 없어 바로 멈출 이유(변경 1-2): AC, 전원 구성표, 전원 모드, 게임 모드."""
    reasons = []
    if checks.get("ac_power") and snap["ac"] is not True:
        reasons.append(f"AC 전원 아님({snap['ac']})")
    for key, field_name, label in (("power_scheme", "scheme", "전원 구성표"), ("power_overlay", "overlay", "전원 모드"),
                                   ("game_mode", "game_mode", "게임 모드")):
        want = checks.get(key)
        if want and snap[field_name] != want:
            reasons.append(f"{label} {snap[field_name]}(기대 {want})")
    return reasons


def forbidden(snap: dict, checks: dict, lists: dict) -> list[dict]:
    return matches(snap["processes"], checks.get("stop", []), lists)


def warned(snap: dict, checks: dict, lists: dict) -> list[dict]:
    return matches(snap["processes"], checks.get("warn", []), lists)


def new_since(before: list[dict], after: list[dict]) -> list[dict]:
    """before에 없던 PID(같은 PID의 다른 이름도 새것으로 본다)."""
    seen = {(proc["pid"], proc["name"]) for proc in before}
    return [proc for proc in after if (proc["pid"], proc["name"]) not in seen]


def brief(snap: dict, checks: dict, lists: dict) -> dict:
    """condition.json에 남길 요약. 프로세스는 걸린 것만 이름·PID로."""
    return {key: snap[key] for key in ("at", "ac", "scheme", "overlay", "game_mode")} | {
        "forbidden": describe(forbidden(snap, checks, lists)), "warn": describe(warned(snap, checks, lists))}
