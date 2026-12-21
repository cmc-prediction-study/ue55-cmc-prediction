"""리슨 서버와 클라이언트를 띄워 시행 하나를 돌린다. 두 프로세스는 저장 뒤 스스로 끝난다."""
import argparse
import re
import sys
import time

from cmclab.launch import DEFAULT_MAP, LaunchConfig, run_pair

# 엔진은 같은 인자의 첫 값만 읽으므로 뒤에 붙인 값은 말없이 무시된다.
RESERVED_ARGS = re.compile(r"^-(PktLag|PktLoss|abslog|ResX|ResY|WinX|WinY"
                           r"|CmcLab\.RunId|CmcLab\.TrialSeconds|CmcLab\.WarmupSeconds"
                           r"|CmcLab\.AdjustmentIntervalOverride|CmcLab\.InstrumentEnabled"
                           r"|CmcLab\.Inject\w+|CmcLab\.InputFile|CmcLab\.RecordEnabled|CmcLab\.PawnType"
                           r"|ini:Game:\[/Script/Engine\.GameNetworkManager\]:MAXPOSITIONERRORSQUARED)=", re.IGNORECASE)


def parse_args(argv: list[str] | None = None) -> LaunchConfig:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rtt-ms", type=int, default=0, help="왕복 지연(ms), 짝수. 양쪽에 편도 R/2씩 건다")
    parser.add_argument("--loss-pct", type=int, default=0, help="클라이언트 송신 손실(%%), 정수 0~100")
    parser.add_argument("--host-fps", type=int, default=60)
    parser.add_argument("--client-fps", type=int, default=60)
    parser.add_argument("--map", default=DEFAULT_MAP, help="Git Bash에서는 MSYS_NO_PATHCONV=1이 필요하다")
    parser.add_argument("--run-id", default="")
    parser.add_argument("--trial-seconds", type=float, default=30, help="시행 길이(초)")
    parser.add_argument("--warmup-seconds", type=float, default=5, help="빙의 뒤 시행 시작까지(초)")
    parser.add_argument("--mpes", type=float, help="MAXPOSITIONERRORSQUARED(cm²). -ini:로 양쪽에 넘긴다. 없으면 엔진 기본")
    parser.add_argument("--adj-interval", type=float,
                        help="서버 CMC NetworkMinTimeBetweenClientAdjustments(초). 없으면 엔진 기본")
    parser.add_argument("--engine-logs", action="store_true",
                        help="p.NetShowCorrections 1, LogNetPlayerMovement Verbose. 확인 회차 전용(측정 중 로그 파일에 쓴다)")
    parser.add_argument("--no-instrument", action="store_true", help="CMC 계측을 끈다. 부하 비교용이다")
    parser.add_argument("--inject-mode", choices=("None", "Sustained", "Pulse"), default="None",
                        help="서버 MaxWalkSpeed 주입")
    parser.add_argument("--inject-delta", type=float, help="기준값에 더할 속도(cm/s, 부호 있음)")
    parser.add_argument("--inject-start", type=float, help="시행 시작 뒤 첫 주입(초)")
    parser.add_argument("--inject-duration", type=float, help="Pulse 한 번의 길이(초)")
    parser.add_argument("--inject-period", type=float, help="Pulse 시작 간격(초)")
    parser.add_argument("--inject-count", type=int, help="Pulse 횟수")
    parser.add_argument("--input-file", default="", help="재생할 입력 파일. 저장소 기준 경로. 예: Inputs/straight.csv")
    parser.add_argument("--record", action="store_true", help="cmclab.RecordInput을 켠다. kind: record")
    parser.add_argument("--check-run", action="store_true", help="사람이 손을 대는 확인 회차. kind: check")
    parser.add_argument("--pawn-type", choices=("character", "baseline"), default="character",
                        help="baseline은 CMC 없는 기준 폰. 블록 E 전용이다")
    parser.add_argument("--no-foreground", action="store_true",
                        help="준비 구간에 클라이언트 창을 앞으로 가져오지 않는다. 시행 중 이탈은 그대로 기록한다")
    parser.add_argument("--extra-host-args", action="append", default=[], metavar="ARG",
                        help='인자 하나씩. -ExecCmds와 -LogCmds는 합쳐진다. 예: --extra-host-args="-ExecCmds=stat unit"')
    parser.add_argument("--extra-client-args", action="append", default=[], metavar="ARG")
    parser.add_argument("--log-cmds", default="", help='엔진 -LogCmds 값. 예: "LogNetPlayerMovement Verbose"')
    parser.add_argument("--startup-timeout", type=float, default=300, help="호스트 수신 대기까지(초). 첫 실행은 늘린다")
    parser.add_argument("--join-timeout", type=float, default=120)
    parser.add_argument("--no-pin-qos", action="store_true")
    # S12 실행 환경. 조건 실행기는 envs/*.yaml로 같은 값을 준다.
    parser.add_argument("--priority", choices=("normal", "high"), default="", help="두 UE 프로세스의 우선순위 클래스(REALTIME 없음)")
    parser.add_argument("--host-affinity", type=lambda text: int(text, 0), default=0, help="호스트 친화도 마스크. 예: 0x0000FF")
    parser.add_argument("--client-affinity", type=lambda text: int(text, 0), default=0, help="클라이언트 친화도 마스크. 예: 0x00FF00")
    parser.add_argument("--core-limit", type=int, default=0, help="두 프로세스에 -corelimit=N")
    parser.add_argument("--fixed-frame", action="store_true", help="호스트에만 bUseFixedFrameRate, FixedFrameRate=--host-fps")
    parser.add_argument("--dry-run", action="store_true", help="명령줄만 출력한다")
    args = parser.parse_args(argv)

    if not 0 <= args.loss_pct <= 100:
        parser.error("--loss-pct must be 0..100")
    if args.host_fps <= 0 or args.client_fps <= 0:
        parser.error("--host-fps and --client-fps must be positive")
    if not args.map.startswith("/Game/"):
        parser.error(f"--map must start with /Game/, got {args.map} (Git Bash path conversion?)")
    if args.inject_mode == "None" and args.inject_delta is not None:
        parser.error("--inject-delta needs --inject-mode")
    if args.pawn_type == "baseline" and (args.inject_mode != "None" or args.record or args.mpes is not None
                                         or args.adj_interval is not None):
        parser.error("--pawn-type baseline has no CMC: inject, record, mpes, adj-interval do not apply")
    for extra in args.extra_host_args + args.extra_client_args:
        if RESERVED_ARGS.match(extra):
            parser.error(f"{extra} conflicts with an argument launch_pair sets itself")
    run_id = args.run_id or time.strftime(f"%Y%m%d_%H%M%S_r{args.rtt_ms}_l{args.loss_pct}")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", run_id):
        parser.error(f"--run-id has characters not allowed in a folder name: {run_id}")

    return LaunchConfig(rtt_ms=args.rtt_ms, loss_pct=args.loss_pct, host_fps=args.host_fps,
                        client_fps=args.client_fps, map=args.map, run_id=run_id, trial_seconds=args.trial_seconds,
                        warmup_seconds=args.warmup_seconds, mpes=args.mpes, adj_interval=args.adj_interval,
                        engine_logs=args.engine_logs, no_instrument=args.no_instrument,
                        inject_mode=args.inject_mode, inject_delta=args.inject_delta,
                        inject_start=args.inject_start, inject_duration=args.inject_duration,
                        inject_period=args.inject_period, inject_count=args.inject_count,
                        input_file=args.input_file, record=args.record, check_run=args.check_run,
                        pawn_type=args.pawn_type, foreground=not args.no_foreground,
                        extra_host_args=args.extra_host_args, extra_client_args=args.extra_client_args,
                        log_cmds=args.log_cmds, startup_timeout_s=args.startup_timeout,
                        join_timeout_s=args.join_timeout, pin_qos=not args.no_pin_qos, priority=args.priority,
                        host_affinity=args.host_affinity, client_affinity=args.client_affinity,
                        core_limit=args.core_limit, fixed_frame=args.fixed_frame, process_snapshot=True,
                        dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(run_pair(parse_args()))
