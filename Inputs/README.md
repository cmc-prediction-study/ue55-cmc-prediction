# 입력 시퀀스

예비 측정용 후보다. 숫자는 후보이고 확정값이 아니다. 형식은 `docs/data_schema.md`의 "입력 파일" 절을 본다.

공통 인자: `--duration 65 --assume-rtt-ms 100 135 --assume-ack-s 0.1 --assume-fps 60 --assume-max-accel 1500`. 명령 앞에 `python tools/gen_input.py`를 붙인다. 같은 명령이면 같은 파일이 나온다.

| 파일 | 명령 | 행 수 | sha256 앞 12자 | 25.8° 초과, 왕복 100 ms | 왕복 135 ms | 중요한 이동, 왕복 100 ms | 왕복 135 ms |
|---|---|---|---|---|---|---|---|
| `straight.csv` | `straight --name straight --fwd 1` | 2 | `293e1d1cc902` | 0.00% | 0.00% | 0.00% | 0.00% |
| `rotate_060.csv` | `rotate --name rotate_060 --fwd 1 --yaw-rate-deg-s 60 --sample-hz 240` | 15601 | `6ebff2393d9b` | 0.00% | 0.00% | 0.00% | 0.00% |
| `rotate_120.csv` | `rotate --name rotate_120 --fwd 1 --yaw-rate-deg-s 120 --sample-hz 240` | 15601 | `4775ed7795fc` | 0.00% | 33.32% | 0.00% | 33.32% |
| `rotate_240.csv` | `rotate --name rotate_240 --fwd 1 --yaw-rate-deg-s 240 --sample-hz 240` | 15601 | `cf8b728a9e2e` | 87.46% | 100.00% | 87.46% | 100.00% |
| `irregular_s1.csv` | `irregular --name irregular_s1 --seed 1 --seg-min 0.5 --seg-max 2 --stop-frac 0.2 --speed-min 0.5 --speed-max 1 --turn-max-deg 120` | 55 | `0e243165fd48` | 5.55% | 7.79% | 11.39% | 15.40% |
| `stopgo_1_2.csv` | `stopgo --name stopgo_1_2 --fwd 1 --stop-s 1 --go-s 2` | 45 | `4399393bb6b1` | 0.00% | 0.00% | 10.33% | 12.16% |

`stopgo_1_2.csv`는 블록 E 전용이다. 정지 1초 ↔ 직진 2초를 되풀이해 60초에 입력 시작이 20번 나온다.

비율은 생성기의 추정이다. 가정: ack 간격 0.1초, 클라이언트 60 fps, 손실 없음. 서버는 `k × 0.1`초에 ack를 보내고, 그때 받은 최신 이동은 왕복의 절반 전에 보낸 것이며, ack는 왕복의 절반 뒤에 도착한다. 프레임이 ack 간격당 6개라 비율은 대략 1/6 단위로 움직인다. 실제 값은 S7이 기록으로 계산한다.

`rec_auto.csv`는 생성기 파일이 아니다. 회차 `s4_rec`이 시험 입력(`TestInputPeriodSeconds=2`)을 `cmclab.RecordInput`으로 녹화한 검증용 파일이고(600행, 10초), 측정에 쓰지 않는다. 사람 녹화 파일은 `docs/reports/S4.md` 체크리스트대로 만든다.

`human1.csv`: **점프 포함, 측정에 쓰지 않음.** 생성기 파일이 아니라 회차 `s4_rec_h`의 사람 녹화 확인 파일이다(2,278행, 37.96초, sha256 앞 12자 `044fd627866c`). 입력 형식에 점프 열이 없어서 재생 경로는 첫 점프(약 5.6초)부터 갈린다.
