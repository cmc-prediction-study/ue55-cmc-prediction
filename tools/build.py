"""CmcLabEditor Win64 Development 빌드. Build.bat의 종료 코드를 그대로 돌려준다."""
import re
import subprocess
import sys
from pathlib import Path

from cmclab.procs import describe, project_processes

BUILD_BAT = Path(r"D:\UE_5.5\Engine\Build\BatchFiles\Build.bat")
PROJECT = Path(__file__).resolve().parent.parent / "CmcLab.uproject"

# 에디터나 -game 프로세스가 DLL을 잡고 있을 때의 실패. 실제 에디터를 띄워 시험하지는 않았다(S0 보고 5절).
DLL_LOCKED = re.compile(r"LNK1104|LNK1168|being used by another process", re.IGNORECASE)

EXIT_PROJECT_RUNNING = 100


def decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("mbcs", "replace")  # 한글 Windows의 MSVC 출력(CP949)


def failure_cause(lines: list[str]) -> str:
    if any(DLL_LOCKED.search(line) for line in lines):
        return ("UnrealEditor-CmcLab.dll is locked. Close every UnrealEditor.exe "
                "running this project (editor or -game), then build again.")
    return "see the compiler or UBT errors above."


def main() -> int:
    sys.stdout.reconfigure(errors="replace")
    running = project_processes(PROJECT.name)
    if running:
        print(f"BUILD REFUSED (exit {EXIT_PROJECT_RUNNING}): close these processes first: {describe(running)}",
              flush=True)
        return EXIT_PROJECT_RUNNING
    cmd = ["cmd", "/c", str(BUILD_BAT), "CmcLabEditor", "Win64", "Development",
           f"-Project={PROJECT}", "-WaitMutex", "-NoHotReloadFromIDE"]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    lines = []
    for raw in proc.stdout:
        line = decode(raw).rstrip()
        print(line, flush=True)
        lines.append(line)
    code = proc.wait()
    if code != 0:
        print(f"BUILD FAILED (exit {code}): {failure_cause(lines)}", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
