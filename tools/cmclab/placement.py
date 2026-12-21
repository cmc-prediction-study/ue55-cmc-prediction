"""S12: UE 프로세스를 멈춘 채 만들고 우선순위·친화도를 건 뒤 깨운다. 다시 읽은 값을 돌려준다(manifest에 남긴다).
REALTIME은 받지 않는다. 시스템 설정은 바꾸지 않고, 실행기가 만든 UE 프로세스와 실행기 자신만 건드린다.
근거: docs/analysis/S12_env_check.md 4절, docs/plans/S12_env_recheck.md 4.3절."""
import ctypes
import struct
from collections import Counter
from ctypes import wintypes

CREATE_SUSPENDED = 0x00000004                                    # WinBase.h
PRIORITY_CLASSES = {"normal": 0x00000020, "high": 0x00000080}    # NORMAL_/HIGH_PRIORITY_CLASS. REALTIME(0x100)은 없다
_TH32CS_SNAPTHREAD = 0x00000004
_THREAD_SUSPEND_RESUME = 0x0002
_THREAD_QUERY_LIMITED_INFORMATION = 0x0800
_RELATION_PROCESSOR_CORE = 0
_INVALID_HANDLE = wintypes.HANDLE(-1).value


class _ThreadEntry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD),
                ("th32OwnerProcessID", wintypes.DWORD), ("tpBasePri", wintypes.LONG), ("tpDeltaPri", wintypes.LONG),
                ("dwFlags", wintypes.DWORD)]


class _GroupAffinity(ctypes.Structure):
    _fields_ = [("Mask", ctypes.c_size_t), ("Group", wintypes.WORD), ("Reserved", wintypes.WORD * 3)]


def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry)]
    k.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry)]
    k.OpenThread.restype = wintypes.HANDLE
    k.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
    k.GetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t)]
    k.GetPriorityClass.argtypes = [wintypes.HANDLE]
    k.GetPriorityClass.restype = wintypes.DWORD
    k.ResumeThread.argtypes = [wintypes.HANDLE]
    k.ResumeThread.restype = wintypes.DWORD
    k.GetThreadGroupAffinity.argtypes = [wintypes.HANDLE, ctypes.POINTER(_GroupAffinity)]
    return k


def creation_flags(priority: str) -> int:
    """멈춘 채 만들고 우선순위 클래스를 처음부터 건다."""
    if priority not in PRIORITY_CLASSES:
        raise ValueError(f"priority={priority!r}: normal 또는 high만 받는다(REALTIME 금지)")
    return CREATE_SUSPENDED | PRIORITY_CLASSES[priority]


def thread_ids(pid: int) -> list[int]:
    k, entry, found = _k32(), _ThreadEntry(), []
    entry.dwSize = ctypes.sizeof(entry)
    snap = k.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
    if not snap or snap == _INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        ok = k.Thread32First(snap, ctypes.byref(entry))
        while ok:
            if entry.th32OwnerProcessID == pid:
                found.append(entry.th32ThreadID)
            ok = k.Thread32Next(snap, ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)
    return found


def readback(handle) -> dict:
    k = _k32()
    process, system = ctypes.c_size_t(), ctypes.c_size_t()
    if not k.GetProcessAffinityMask(handle, ctypes.byref(process), ctypes.byref(system)):
        raise ctypes.WinError(ctypes.get_last_error())
    return {"priority_class": k.GetPriorityClass(handle), "process_mask": process.value, "system_mask": system.value}


def apply_mask(handle, mask: int) -> dict:
    """프로세스 친화도를 건다(0이면 그대로). 실행 중에 부르면 프로세스의 스레드에 다시 걸린다. 다시 읽은 값을 돌려준다."""
    k = _k32()
    if mask and not k.SetProcessAffinityMask(handle, mask):
        raise ctypes.WinError(ctypes.get_last_error())
    return readback(handle) | {"requested_mask": mask}


def resume(pid: int) -> int:
    """멈춘 채 만든 프로세스의 스레드(새 프로세스는 주 스레드 1개)를 깨운다. 깨운 스레드 수."""
    k, count = _k32(), 0
    for tid in thread_ids(pid):
        handle = k.OpenThread(_THREAD_SUSPEND_RESUME, False, tid)
        if handle:
            count += k.ResumeThread(handle) != 0xFFFFFFFF
            k.CloseHandle(handle)
    return count


def thread_masks(pid: int) -> dict:
    k, masks, unreadable = _k32(), Counter(), 0
    for tid in thread_ids(pid):
        handle = k.OpenThread(_THREAD_QUERY_LIMITED_INFORMATION, False, tid)
        affinity = _GroupAffinity()
        if handle and k.GetThreadGroupAffinity(handle, ctypes.byref(affinity)):
            masks[f"0x{affinity.Mask:06x}"] += 1
        else:
            unreadable += 1
        if handle:
            k.CloseHandle(handle)
    return {"threads": sum(masks.values()) + unreadable, "masks": dict(masks), "unreadable": unreadable}


def outside(found: dict, mask: int) -> int:
    return sum(count for text, count in found["masks"].items() if int(text, 16) & ~mask)


def check_threads(handle, pid: int, mask: int) -> dict:
    """접속 뒤·시행 전에 부른다. 마스크 밖 스레드가 있으면 프로세스 친화도를 한 번 다시 걸고 다시 읽는다(계획 해석 3)."""
    before = thread_masks(pid)
    result = {"mask": mask, "readback": readback(handle), "before": before, "outside_before": outside(before, mask),
              "reapplied": False}
    if result["outside_before"]:
        result["readback_reapplied"] = apply_mask(handle, mask)
        result["after"] = thread_masks(pid)
        result["reapplied"] = True
    result["outside_after"] = outside(result.get("after", before), mask)
    return result


def set_self_affinity(mask: int) -> dict:
    """실행기 자신(과 그 뒤에 만드는 자식 git 등)을 묶는다. UE 프로세스는 따로 건다."""
    if not mask:
        return {"set": False}
    k = _k32()
    return {"set": True} | apply_mask(k.GetCurrentProcess(), mask)


def logical_processors() -> dict[int, int]:
    """논리 프로세서 번호 → 효율 등급(높을수록 성능 코어). GetLogicalProcessorInformationEx(RelationProcessorCore).
    항목: Relationship(4), Size(4), Flags(1), EfficiencyClass(1), …, 그룹 마스크는 항목 앞에서 +32(그룹 0만 본다)."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    size = wintypes.DWORD(0)
    k.GetLogicalProcessorInformationEx(_RELATION_PROCESSOR_CORE, None, ctypes.byref(size))
    buffer = (ctypes.c_byte * size.value)()
    if not k.GetLogicalProcessorInformationEx(_RELATION_PROCESSOR_CORE, buffer, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    raw, offset, out = bytes(buffer), 0, {}
    while offset < size.value:
        _, item_size = struct.unpack_from("<II", raw, offset)
        efficiency = struct.unpack_from("<B", raw, offset + 9)[0]
        mask = struct.unpack_from("<Q", raw, offset + 32)[0]
        out.update({bit: efficiency for bit in range(64) if mask >> bit & 1})
        offset += item_size
    return out
