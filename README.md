# ue55-cmc-prediction: UE 5.5.4 CMC 자기 예측·서버 보정 측정 도구

Unreal Engine 5.5.4 CharacterMovementComponent(CMC)가 리슨 서버에서 하는 클라이언트 자기 예측과 서버 보정을 측정한 연구의 계측·분석 코드와, UE 5.5 문서(또는 엔진 주석)와 5.5.4 소스가 다른 곳 19개의 목록이다.

- 논문: 「Unreal Engine 5 캐릭터 이동의 클라이언트 자기 예측과 서버 보정 메커니즘 분석」(Analysis of Client Self-Prediction and Server Correction Mechanisms for Character Movement in Unreal Engine 5), 정보과학회논문지 투고(심사 기간에는 저자를 밝히지 않는다)
- 판: 태그 `v1.0`. 연구에 쓴 코드의 스냅숏(커밋 1개)이다.
- **측정 결과와 원자료(회차 기록)는 이 저장소에 없다.** 아래 명령으로 측정하고 분석한다.
- 이 저장소의 코드와 문서는 AI 코딩 도구(Claude Code)를 써서 작성했다.

## 담은 것

| 경로 | 내용 |
|---|---|
| `docs/DISCREPANCIES.md` | UE 5.5 문서(또는 엔진 주석)와 5.5.4 소스가 다른 곳 19개(엔진 파일:줄). 논문 표 2가 요약한 차이의 전체 목록 |
| `Source/CmcLab/` | 측정 도구 C++ 모듈: 계측 CMC(`CmcLabCharacterMovementComponent`), 오차 주입기(`CmcLabErrorInjectorComponent`), 입력 재생·녹화(`CmcLabInputSequence`), 기준 폰(`CmcLabBaselinePawn`), 회차 실행·기록(`CmcLabRunSubsystem`) |
| `Config/`, `CmcLab.uproject`, `Content/CmcLab/Maps/Flat.umap` | 프로젝트 설정과 측정 맵 |
| `tools/` | 빌드(`build.py`), 호스트·클라이언트 두 프로세스 실행(`launch_pair.py`), 조건 실행기(`run_conditions.py`), 실행 환경 점검, 입력 파일 생성(`gen_input.py`), 표·대조 스크립트, 템플릿 콘텐츠 복사(`fetch_template_content.py`) |
| `analysis/` | 지표·판정 코드(`tools/analyze.py`가 부른다)와 시험 |
| `docs/hypotheses_and_criteria.md`, `docs/criteria.yaml` | 가설과 판정 기준 |
| `conditions/`, `conditions_cmp/` | 조건표(`conditions/main.yaml`: 본 측정 38조건, 190회차) |
| `envs/` | 실행 환경 프로필(프로세스 우선순위, CPU 친화도, 금지 프로세스) |
| `Inputs/` | 재생할 입력 파일 |
| `tools/review/s20_values.py`, `tools/review/s20_lib.py` | 논문의 사분위범위와 Mann-Whitney U 값을 원자료에서 다시 낸 스크립트 |

`docs/hypotheses_and_criteria.md`, `docs/criteria.yaml`, `conditions/decisions.yaml`, `conditions/main.yaml`은 본 측정 전(2026-11-02)에 사전 등록한 파일이라 그대로 두었다. 이 파일들과 코드에 나오는 S3, S11 같은 번호는 연구 중 작업 단계의 번호이고, 여기서 가리키는 다른 문서(계획, 보고, 설계, 기록 형식)는 이 저장소에 넣지 않았다.

## 필요한 것

- Windows 10/11 PC 한 대. 호스트(리슨 서버)와 클라이언트를 같은 PC에서 두 프로세스로 띄우고 127.0.0.1로 잇는다.
- Unreal Engine **5.5.4**(Changelist 40574608, Epic Games 런처 배포판). 다른 버전은 확인하지 않았다.
- Visual Studio 2022(필요한 구성 요소는 `.vsconfig`)
- Python 3.13(3.13.2로 확인)과 `requirements.txt`의 패키지
- 엔진 경로 `D:\UE_5.5`가 `tools/build.py:9`와 `tools/cmclab/launch.py:22`에 적혀 있다. 엔진이 다른 곳에 있으면 이 두 줄을 고치고 커밋한다(조건 실행기는 측정·분석 경로에 커밋하지 않은 변경이 있으면 시작하지 않는다).

## 준비

PowerShell에서 저장소 폴더를 기준으로 실행한다.

1. Python 환경: `python -m venv .venv` 뒤 `.venv\Scripts\python -m pip install -r requirements.txt`
2. 템플릿 콘텐츠: `.venv\Scripts\python tools\fetch_template_content.py --engine D:\UE_5.5`. 엔진 설치의 Third Person 템플릿에서 212개 파일을 `Content/`로 복사하고 `tools/template_content.csv`의 sha256으로 확인한다. 게임 모드의 기본 폰이 템플릿 애셋(`/Game/ThirdPerson/Blueprints/BP_ThirdPersonCharacter`)이라 이 단계가 필요하다. 복사한 파일은 `.gitignore`가 무시한다.
3. 빌드(CmcLabEditor, Win64, Development): `.venv\Scripts\python tools\build.py`. UE 에디터와 Live Coding을 끈 상태에서 한다. 패킷 에뮬레이션이 Shipping 빌드에는 들어가지 않으므로 Shipping으로 재지 않는다.

## 측정

- 한 회차: `.venv\Scripts\python tools\launch_pair.py --rtt-ms 100 --loss-pct 0 --host-fps 60 --client-fps 60 --run-id <이름> --trial-seconds 60` → `Runs\<이름>\`. 왕복 지연 R은 호스트와 클라이언트에 R/2씩 편도로 건다. 입력 재생은 `--input-file Inputs\straight.csv`, 오차 주입은 `--inject-mode Sustained --inject-delta -30 --inject-start 5`처럼 붙인다.
- 본 측정 조건 전체(38조건, 190회차, 약 4.9시간, 그동안 PC를 쓰지 않는다): `.venv\Scripts\python tools\run_conditions.py --set main --run-prefix <접두어> --seed 20261102 --env envs\main2.yaml`. 목록과 예상 시간만 보려면 `--dry-run`을 붙인다. 멈춘 뒤 이어 하려면 `--seed`를 빼고 `--resume`을 붙인다.
- `envs\main2.yaml`의 CPU 친화도, 코어 수, 금지 프로세스는 이 연구에 쓴 PC 기준이다. 다른 PC에서는 맞게 고쳐 쓴다.
- 사전 점검 `tools\s10_precheck.py`는 등록 태그 `prereg-v1`의 등록 파일과 지금 파일을 비교한다. 이 저장소에는 그 태그가 없어 이 점검은 끝까지 돌지 않는다.

## 분석

- 판정: `.venv\Scripts\python tools\analyze.py "<접두어>_*" --exclude "*_redo*" --out results\<이름>\ --figures-dir fig` → `judgment.md`, `judgment.csv`, `hypotheses.csv`, `per_run.csv` 등. 판정 기준은 `docs\criteria.yaml`, 분석 값은 `analysis\params.yaml`에서 읽는다.
- 손 계산 대조: `.venv\Scripts\python tools\s11_handcheck.py --main results\<이름> --prefix <접두어>`
- 논문의 사분위범위·Mann-Whitney U 값: `.venv\Scripts\python tools\review\s20_values.py`. 원자료 `Runs\main2_*`와 판정 출력 `results\main2\per_run.csv`가 있어야 돈다.
- 시험: `.venv\Scripts\python -m pytest analysis\tests -q`. 원자료가 필요한 시험은 건너뛴다. `analysis/tests/test_s12_env.py`의 `test_options_off_reproduces_s10_cmdlines`(3개)는 측정 때의 명령줄을 저장소 경로(`D:\Research\CmcLab`)째 저장해 두고 비교하므로, 저장소가 그 경로에 있을 때만 통과한다.

## 라이선스

- `docs/` 밖의 파일(코드, 설정, 입력 파일): MIT(`LICENSE`)
- `docs/`의 문서(`DISCREPANCIES.md`, `hypotheses_and_criteria.md`, `criteria.yaml`): CC BY 4.0(`LICENSE-docs`)
- Third Person C++ 템플릿에서 만든 소스 9개의 Epic 부분과 템플릿 콘텐츠는 Unreal Engine EULA를 따른다(`NOTICE`).

## English summary

Measurement and analysis code from a study of client-side self-prediction and server correction in the CharacterMovementComponent of Unreal Engine 5.5.4 on a listen server (host and client as two processes on one PC, with packet emulation), and `docs/DISCREPANCIES.md`, a list of 19 places where the UE 5.5 documentation (or an engine comment) and the 5.5.4 source disagree. Paper: "Analysis of Client Self-Prediction and Server Correction Mechanisms for Character Movement in Unreal Engine 5" (submitted to the Journal of KIISE; authors withheld during review). Measurement results and raw data are not included. Requirements: Windows, UE 5.5.4 (CL 40574608), Visual Studio 2022, Python 3.13 with `requirements.txt`. Copy the Third Person template content from your engine installation with `tools/fetch_template_content.py` (checked by SHA-256), build with `tools/build.py`, measure with `tools/launch_pair.py` or `tools/run_conditions.py`, and judge with `tools/analyze.py`. The engine path `D:\UE_5.5` is set in `tools/build.py:9` and `tools/cmclab/launch.py:22`. License: MIT for code, CC BY 4.0 for the documents in `docs/`; see `NOTICE` for the Epic template parts. The code and documents were written with an AI coding tool (Claude Code).
