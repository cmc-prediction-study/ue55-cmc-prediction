"""입력 시퀀스 CSV를 만든다. 형식은 docs/data_schema.md. 숫자는 모두 인자다. 같은 인자면 같은 파일이 나온다."""
import argparse
import json
import math
import random
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HEADER = "t_s,move_fwd,move_right,yaw_deg"
ACCEL_DOT_THRESHOLD = 0.9   # CMC.cpp:12277
ACCEL_MAG_THRESHOLD = 1.0   # CMC.cpp:12276
NOT_PARAMS = ("name", "pattern", "seed", "force", "assume_rtt_ms", "assume_ack_s", "assume_fps", "assume_max_accel")


def straight(args) -> list[tuple]:
    return [(0.0, args.fwd, 0.0, args.yaw_deg), (args.duration, args.fwd, 0.0, args.yaw_deg)]


def rotate(args) -> list[tuple]:
    steps = round(args.duration * args.sample_hz)
    return [(i / args.sample_hz, args.fwd, 0.0, args.yaw_deg + args.yaw_rate_deg_s * i / args.sample_hz)
            for i in range(steps + 1)]


def irregular(args) -> list[tuple]:
    rng = random.Random(args.seed)
    rows, t, yaw = [], 0.0, args.yaw_deg
    while t < args.duration:
        if rng.random() < args.stop_frac:
            fwd = 0.0
        else:
            fwd = rng.uniform(args.speed_min, args.speed_max)
            yaw += rng.uniform(-args.turn_max_deg, args.turn_max_deg)
        rows.append((t, fwd, 0.0, yaw))
        t += rng.uniform(args.seg_min, args.seg_max)
    rows.append((args.duration, rows[-1][1], 0.0, rows[-1][3]))
    return rows


def stopgo(args) -> list[tuple]:
    """정지로 시작한다. 입력 시작마다 폰이 서 있어야 반응 지연을 잴 수 있다(블록 E)."""
    rows, index, cycle = [], 0, args.stop_s + args.go_s
    while (start := index * cycle) < args.duration:
        rows.append((start, 0.0, 0.0, args.yaw_deg))
        if start + args.stop_s < args.duration:
            rows.append((start + args.stop_s, args.fwd, 0.0, args.yaw_deg))
        index += 1
    rows.append((args.duration, rows[-1][1], 0.0, args.yaw_deg))
    return rows


def accel_at(rows: list[tuple], cursor: int, t: float) -> tuple[int, tuple[float, float]]:
    """t 이하 마지막 행의 입력을 월드 평면 벡터로 돌려준다. 크기는 1로 자른다(CMC.cpp:7879)."""
    while cursor + 1 < len(rows) and rows[cursor + 1][0] <= t:
        cursor += 1
    _, fwd, right, yaw = rows[cursor]
    rad = math.radians(yaw)
    x = fwd * math.cos(rad) - right * math.sin(rad)
    y = fwd * math.sin(rad) + right * math.cos(rad)
    size = math.hypot(x, y)
    return cursor, (x / size, y / size) if size > 1 else (x, y)


def important_estimate(rows: list[tuple], rtt_s: float, ack_s: float, fps: float, max_accel: float) -> dict:
    """프레임마다 '마지막 확인된 이동'과 비교한 비율. 가정: 서버는 k*ack_s에 ack를 보내고, 그때 받은 최신 이동은
    rtt/2 전에 보낸 것이며, ack는 rtt/2 뒤 도착한다. 손실 없음. 실제 값은 S7이 기록으로 계산한다."""
    over, important, total = 0, 0, 0
    now_cursor, acked_cursor = 0, 0
    for i in range(round(rows[-1][0] * fps)):
        t = i / fps
        acked_t = math.floor((t - rtt_s / 2) / ack_s) * ack_s - rtt_s / 2
        if acked_t < 0:
            continue
        now_cursor, now = accel_at(rows, now_cursor, t)
        acked_cursor, acked = accel_at(rows, acked_cursor, acked_t)
        now_size, acked_size = math.hypot(*now), math.hypot(*acked)
        dot = (now[0] * acked[0] + now[1] * acked[1]) / (now_size * acked_size) if now_size and acked_size else 0.0
        total += 1
        over += bool(now_size and acked_size and dot < ACCEL_DOT_THRESHOLD)
        important += now != acked and (abs(now_size - acked_size) * max_accel > ACCEL_MAG_THRESHOLD
                                       or dot < ACCEL_DOT_THRESHOLD)
    return {"rtt_s": rtt_s, "ack_interval_s": ack_s, "client_fps": fps, "max_accel": max_accel,
            "frames": total, "over_25_8": round(over / total, 4), "important": round(important / total, 4)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="pattern", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--name", required=True, help="Inputs/<name>.csv")
    common.add_argument("--duration", type=float, required=True, help="파일 길이(초). 시행보다 길어야 한다")
    common.add_argument("--yaw-deg", type=float, default=0.0, help="시작 yaw(도). 0이면 +X")
    common.add_argument("--assume-rtt-ms", type=float, nargs="+", required=True, help="25.8° 추정의 왕복 지연 가정")
    common.add_argument("--assume-ack-s", type=float, required=True, help="25.8° 추정의 ack 간격 가정")
    common.add_argument("--assume-fps", type=float, required=True)
    common.add_argument("--assume-max-accel", type=float, required=True, help="런타임 MaxAcceleration(cm/s²)")
    common.add_argument("--force", action="store_true", help="있는 파일을 덮어쓴다")
    for name in ("straight", "rotate", "stopgo"):
        one = sub.add_parser(name, parents=[common])
        one.add_argument("--fwd", type=float, required=True, help="앞 입력 -1~1")
    rot = sub.choices["rotate"]
    rot.add_argument("--yaw-rate-deg-s", type=float, required=True)
    rot.add_argument("--sample-hz", type=float, required=True, help="행 간격. 프레임률의 배수로 줘야 yaw 걸음이 고르다")
    go = sub.choices["stopgo"]
    go.add_argument("--stop-s", type=float, required=True, help="정지 길이(초). 최대 왕복 지연 + 정지 시간보다 길어야 한다")
    go.add_argument("--go-s", type=float, required=True, help="직진 길이(초)")
    irr = sub.add_parser("irregular", parents=[common])
    irr.add_argument("--seed", type=int, required=True)
    for flag in ("--seg-min", "--seg-max", "--stop-frac", "--speed-min", "--speed-max", "--turn-max-deg"):
        irr.add_argument(flag, type=float, required=True)
    args = parser.parse_args()

    rows = {"straight": straight, "rotate": rotate, "irregular": irregular, "stopgo": stopgo}[args.pattern](args)
    params = {key: value for key, value in sorted(vars(args).items()) if key not in NOT_PARAMS}
    estimates = [important_estimate(rows, rtt / 1000, args.assume_ack_s, args.assume_fps, args.assume_max_accel)
                 for rtt in args.assume_rtt_ms]
    lines = ["# cmclab_input v1", f"# pattern={args.pattern}", f"# seed={getattr(args, 'seed', '')}",
             f"# params={json.dumps(params, sort_keys=True)}", f"# important_est={json.dumps(estimates)}", HEADER]
    lines += [f"{t:.6f},{fwd:.6f},{right:.6f},{yaw:.6f}" for t, fwd, right, yaw in rows]

    out = REPO / "Inputs" / f"{args.name}.csv"
    if out.exists() and not args.force:
        print(f"{out} already exists")
        return 1
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    print(out, len(rows), "rows", estimates)
    return 0


if __name__ == "__main__":
    sys.exit(main())
