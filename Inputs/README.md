# 입력 시퀀스

재생할 입력 파일이다. 본 측정에는 `straight.csv`(블록 A~D), `rotate_240.csv`, `irregular_s1.csv`(블록 C), `stopgo_1_2.csv`(블록 E)를 썼고, `rotate_060.csv`, `rotate_120.csv`는 예비 측정에만 썼다. 생성기 파일은 `#`로 시작하는 머리 줄(생성 인자와 아래 추정 비율) 뒤에 `t_s,move_fwd,move_right,yaw_deg` 열이 온다.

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

비율은 생성기의 추정이다. `25.8° 초과`는 가속 방향이 마지막으로 확인(ack)된 이동과 25.8° 넘게 다른 프레임의 비율이다(엔진의 AccelDotThreshold 0.9, CMC.cpp:12277). `중요한 이동`은 가속 방향이나 크기가 확인된 이동과 달라 엔진이 중요한 이동으로 볼 프레임의 비율이다(CMC.cpp:12276-12277). 가정: ack 간격 0.1초, 클라이언트 60 fps, 손실 없음. 서버는 `k × 0.1`초에 ack를 보내고, 그때 받은 최신 이동은 왕복의 절반 전에 보낸 것이며, ack는 왕복의 절반 뒤에 도착한다. 프레임이 ack 간격당 6개라 비율은 대략 1/6 단위로 움직인다. 측정에서의 실제 값은 계측 기록의 `important` 열(엔진 함수 값)로 계산한다.

`rec_auto.csv`는 생성기 파일이 아니다. 회차 `s4_rec`이 시험 입력(`TestInputPeriodSeconds=2`)을 `cmclab.RecordInput`으로 녹화한 검증용 파일이고(600행, 10초), 측정에 쓰지 않는다.

`human1.csv`: **점프 포함, 측정에 쓰지 않음.** 생성기 파일이 아니라 회차 `s4_rec_h`의 사람 녹화 확인 파일이다(2,278행, 37.96초, sha256 앞 12자 `044fd627866c`). 입력 형식에 점프 열이 없어서 재생 경로는 첫 점프(약 5.6초)부터 갈린다.
