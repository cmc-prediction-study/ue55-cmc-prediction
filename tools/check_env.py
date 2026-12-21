"""Runs/<run-id>의 로그와 run_info에서 실험 환경 근거를 찾아 표로 출력한다. 찾지 못한 항목은 찾지 못했다고 적는다."""
import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

RUNS = Path(__file__).resolve().parent.parent / "Runs"
NOT_FOUND = "찾지 못함"


@dataclass
class Item:
    name: str
    log: str                # host 또는 client
    pattern: str            # 첫 그룹이 값이다
    expect: object = None   # None이면 값만 보여 준다. 숫자는 숫자로 비교한다.
    column: str = ""        # 있으면 pattern 대신 <log>_run_info.csv의 이 열을 읽는다.


def _cvar(name: str, log: str, expect: object = None) -> Item:
    return Item(name, log, rf'{re.escape(name)} = "([^"]*)"', expect)


def _info(name: str, column: str, expect: object = None, log: str = "host") -> Item:
    return Item(name, log, "", expect, column)


def items(args: dict) -> list[Item]:
    lag = args["rtt_ms"] // 2
    map_path = args["map"]
    mpes = 3 if args.get("mpes") is None else args["mpes"]
    adj = 0.1 if args.get("adj_interval") is None else args["adj_interval"]
    baseline = args.get("pawn_type") == "baseline"    # 기준 폰은 CMC가 없어 클래스 열이 비고 간격 열이 -1이다.
    rows: list[Item] = []
    for log in ("host", "client"):
        rows += [
            Item("엔진 버전", log, r"LogInit: Engine Version: (\S+)", "5.5.4-40574608+++UE5+Release-5.5"),
            Item("빌드 구성", log, r"LogInit: Build Configuration: (\w+)", "Development"),
            Item("GPU", log, r"LogRHI:\s+Name: (.+)"),
            Item("넷 드라이버 정의", log, r"InitBase \S+ \(NetDriverDefinition (\w+)\)", "GameNetDriver"),
            Item("복제 모델 (Iris 꺼짐)", log, r"InitBase .* using replication model (\w+)", "Generic"),
            _cvar("net.Iris.UseIrisReplication", log, 0),
            Item("PktLag 편도(ms)", log, r"PktLag set to (\d+)", lag),
            Item("PktLoss(%)", log, r"PktLoss set to (\d+)", args["loss_pct"] if log == "client" else 0),
            _cvar("t.MaxFPS", log, args[f"{log}_fps"]),
            _cvar("r.VSync", log, 0),
            _cvar("r.SetRes", log),
            _cvar("t.IdleWhenNotForeground", log, 0),
            _cvar("r.RayTracing", log, 0),
            _cvar("r.DynamicGlobalIlluminationMethod", log, 0),
            _cvar("r.ReflectionMethod", log, 0),
            _cvar("r.Shadow.Virtual.Enable", log, 0),
            _cvar("r.GenerateMeshDistanceFields", log, 0),
            Item("레이 트레이싱 로그", log, r"Ray tracing is (\w+)", "disabled"),
            Item("맵 로드 완료", log, rf"Took [\d.]+ seconds to LoadMap\(({re.escape(map_path)})\)", map_path),
            Item("엔진 초기화 시간(초)", log, r"\(Engine Initialization\) Total time: ([\d.]+) seconds"),
            # S12: -corelimit가 있으면 그 값, 없으면 기록만(main은 16).
            Item("CPU 코어 수(Cores=)", log, r"LogInit: CPU Page size=\d+, Cores=(\d+)", args.get("core_limit") or None),
            Item("캐시에 없던 셰이더 맵", log, r"Missing cached shadermap for (\S+)"),
            Item("실패 줄", log, r"(BroadcastNetworkFailure|TravelFailure:|NetworkFailure:|Critical error)"),
        ]
    rows += [
        Item("넷 드라이버 클래스", "host", r"Def:GameNetDriver (\w+?)_\d+ IpNetDriver listening", "IpNetDriver"),
        Item("수신 포트", "host", r"IpNetDriver listening on port (\d+)", 7777),
        Item("맵", "host", r"LoadMap: ([^?\s]+)", map_path),
        Item("NetSpeed", "host", r"Client netspeed is (\d+)", 100000),
        Item("접속 완료", "host", r"Join succeeded: (.+)"),
        Item("AI 로깅 꺼짐", "host", r"bDisableAILogging = (\w+)", "True"),
        Item("NetClientTicksPerSecond", "host", r"NetClientTicksPerSecond = ([\d.]+)", 200),
        Item("MaxClientRate", "host", r"MaxClientRate = (\d+)", 100000),
        Item("MAXPOSITIONERRORSQUARED (로그)", "host", r"MAXPOSITIONERRORSQUARED = ([\d.]+)", mpes),
        _info("MAXPOSITIONERRORSQUARED (run_info)", "mpes_cm2", mpes),
        _info("NetworkMinTimeBetweenClientAdjustments", "adj_interval_s", -1 if baseline else adj),
        _info("NetworkMinTimeBetweenClientAdjustmentsLargeCorrection", "adj_interval_large_s", -1 if baseline else 0.05),
        _info("MaxWalkSpeed (클라이언트 폰의 서버 값)", "max_walk_speed", 500),
        Item("바닥 Mobility (로그)", "host", r"PersistentLevel\.Floor_\d+\.\w+\.Mobility = (\w+)", "Static"),
        _info("폰 아래 바닥 Mobility", "base_mobility", "EComponentMobility::Static"),
        Item("바닥 스케일", "host", r"PersistentLevel\.Floor_\d+\.\w+\.RelativeScale3D = (.+)"),
        _info("폰 캡슐 반지름(cm)", "capsule_radius_cm"),
        _info("폰 캡슐 반높이(cm)", "capsule_half_height_cm"),
        _info("CMC 클래스 (호스트)", "cmc_class", "" if baseline else "CmcLabCharacterMovementComponent"),
        _info("CMC 클래스 (클라이언트)", "cmc_class", "" if baseline else "CmcLabCharacterMovementComponent", "client"),
        _info("폰 클래스 (호스트)", "pawn_class", "CmcLabBaselinePawn" if baseline else None),
        _info("폰 클래스 (클라이언트)", "pawn_class", "CmcLabBaselinePawn" if baseline else None, "client"),
        _info("호스트 폰 있음", "local_has_pawn", 0),
        _info("호스트 월드의 폰 수", "pawns_in_world", 1),
        _info("Iris (호스트)", "iris", 0),
        _info("Iris (클라이언트)", "iris", 0, "client"),
        _info("클라이언트 폰 있음", "local_has_pawn", 1, "client"),
        _info("시작 위치 X (호스트)", "pawn_loc_x"),
        _info("시작 위치 Y (호스트)", "pawn_loc_y"),
        _info("시작 위치 Z (호스트)", "pawn_loc_z"),
        Item("클라이언트 NetSpeed", "client", r"Game client on port \d+, rate (\d+)", 100000),
        Item("서버 맵 (Welcome)", "client", r"Welcomed by server \(Level: (.*?), Game:", map_path),
        Item("게임 모드 (Welcome)", "client", r"Welcomed by server .*Game: (.*)\)", "/Script/CmcLab.CmcLabGameMode"),
    ]
    return rows


def _matches(value: str, expect: object) -> bool:
    if isinstance(expect, (int, float)):
        try:
            return abs(float(value) - float(expect)) < 1e-4     # run_info의 float는 %.9g라 0.2가 0.200000003이다.
        except ValueError:
            return False
    return value == expect


def _run_info(run_dir: Path, log: str) -> dict:
    path = run_dir / f"{log}_run_info.csv"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    return rows[0] if rows else {}


def evaluate_info(item: Item, info: dict) -> tuple[str, str, str]:
    if item.column not in info:
        return NOT_FOUND, "", NOT_FOUND if item.expect is not None else "-"
    value = info[item.column]
    verdict = "-" if item.expect is None else "O" if _matches(value, item.expect) else "X"
    return value, f"{item.log}_run_info.csv:{item.column}", verdict


def evaluate(item: Item, lines: list[str]) -> tuple[str, str, str]:
    """(찾은 값, 근거 줄, 판정). 같은 줄이 여러 번이면 모든 값이 기대와 같아야 O다."""
    hits = [(number, match.group(1)) for number, line in enumerate(lines, 1)
            if (match := re.search(item.pattern, line))]
    if not hits:
        return NOT_FOUND, "", NOT_FOUND if item.expect is not None else "-"
    values = sorted({value for _, value in hits})
    where = f"{item.log}.log:{hits[0][0]}" + (f" 외 {len(hits) - 1}줄" if len(hits) > 1 else "")
    verdict = "-" if item.expect is None else "O" if all(_matches(v, item.expect) for v in values) else "X"
    return ", ".join(values), where, verdict


def check(run_dir: Path) -> list[tuple[Item, str, str, str]]:
    """(항목, 찾은 값, 근거 줄, 판정). 판정 X와 '찾지 못함'은 기대와 다르다는 뜻이다. 실행기와 요약이 함께 쓴다."""
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    logs = {}
    for name in ("host", "client"):
        path = run_dir / f"{name}.log"
        logs[name] = path.read_text(encoding="utf-8-sig", errors="replace").splitlines() if path.exists() else []
    return [(item, *(evaluate_info(item, _run_info(run_dir, item.log)) if item.column else evaluate(item, logs[item.log])))
            for item in items(manifest["args"])]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    run_dir = RUNS / parser.parse_args().run_id
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    print(f"run: {manifest['run_id']} / result: {manifest['result']} / started: {manifest['started_at']}")
    print("| 항목 | 로그 | 찾은 값 | 기대 | 판정 | 근거 줄 |")
    print("|---|---|---|---|---|---|")
    failed = 0
    for item, value, where, verdict in check(run_dir):
        expect = "" if item.expect is None else item.expect
        print(f"| {item.name} | {item.log} | {value} | {expect} | {verdict} | {where} |")
        failed += verdict in ("X", NOT_FOUND)
    print(f"failed: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
