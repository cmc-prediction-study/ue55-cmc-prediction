"""실행 중인 에디터와 빌드 도구를 찾는다. launch.py와 build.py가 함께 쓴다."""
import json
import subprocess

_QUERY = (
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
    "Get-CimInstance Win32_Process -Filter \"Name='UnrealEditor.exe' OR Name='UnrealEditor-Cmd.exe' "
    "OR Name='UnrealBuildTool.exe' OR Name='dotnet.exe'\" "
    "| Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"
)


def engine_processes() -> list[dict]:
    """에디터 명령줄에는 인증 인자가 있을 수 있다. CommandLine은 판별에만 쓰고 출력하거나 저장하지 않는다."""
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _QUERY],
                         capture_output=True, encoding="utf-8-sig", errors="replace", check=True).stdout.strip()
    rows = json.loads(out) if out else []
    rows = [rows] if isinstance(rows, dict) else rows
    return [row for row in rows
            if row["Name"] != "dotnet.exe" or "UnrealBuildTool" in (row["CommandLine"] or "")]


def project_processes(project_file_name: str) -> list[dict]:
    return [row for row in engine_processes()
            if project_file_name.lower() in (row["CommandLine"] or "").lower()]


def describe(rows: list[dict]) -> str:
    return ", ".join(f"{row['Name']} (PID {row['ProcessId']})" for row in rows)
