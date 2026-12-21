# Documentation vs. source: CharacterMovementComponent networking in UE 5.5

This list accompanies the paper "Analysis of Client Self-Prediction and Server Correction Mechanisms for Character Movement in Unreal Engine 5" (Journal of KIISE, under review). Table 2 of the paper summarizes the main discrepancies in seven rows, covering items 2, 3, 4 and 5 (one row), 13, 17, 18, and 19 of this list.

- Documentation: Epic Games, "Understanding Networked Movement in the Character Movement Component for Unreal Engine," Unreal Engine 5.5 Documentation (`application_version=5.5`), downloaded 2026-10-15.
- Source: Unreal Engine 5.5.4, Changelist 40574608. This repository contains no engine source code; it gives file paths and line numbers only.
- Paths are under `Engine/Source/Runtime/Engine/`. CMC.cpp = `Private/Components/CharacterMovementComponent.cpp`, CMC.h = `Classes/GameFramework/CharacterMovementComponent.h`, GNM.cpp = `Private/GameNetworkManager.cpp`, ND.cpp = `Private/NetDriver.cpp`, PC.cpp = `Private/PlayerController.cpp`, LevelTick.cpp = `Private/LevelTick.cpp`, World.h = `Classes/Engine/World.h`. BaseGame.ini is under `Engine/Config/`.
- Types: **Different** (documentation and source disagree), **Not documented** (documentation does not mention it), **Missing detail** (correct but omits details), **Comment vs. code** (an engine comment disagrees with the code).
- Items 1–18 come from the source analysis. Item 19 was found in post-hoc analysis of the main measurement and was not part of the hypothesis tests.

| No. | Item | UE 5.5 documentation (or engine comment) | UE 5.5.4 source (file:line) | Type |
|---|---|---|---|---|
| 1 | Correction decision | Checks whether the error is large enough to correct | A movement mode mismatch triggers a correction regardless of position (CMC.cpp:10299-10303). The position tolerance is 3.0 cm² (BaseGame.ini:24, GNM.cpp:164-167) | Missing detail |
| 2 | Correction interval | ClientErrorUpdateRateLimit sets the minimum delay | Default 0 (BaseGame.ini:39). It is used when entering the error check (CMC.cpp:9950-9957, GNM.cpp:153-155). The send interval is NetworkMinTimeBetweenClientAdjustments, 0.1 s (CMC.cpp:692, 10809-10814) | Different |
| 3 | Return value of WithinUpdateDelayBounds | No correction is issued if false | If true, the function returns without checking the error (CMC.cpp:9953-9956). The reference time is the last correction decision time (CMC.cpp:10196) | Different |
| 4 | Lost moves | Resent and evaluated | Only the oldest important move is resent (CMC.cpp:8696-8710, 12565-12593) | Different |
| 5 | Loss and correction | A dropped move requires a correction | The missing interval is filled with the input of the next move; the comment says the purpose is to avoid corrections (CMC.cpp:12267-12269) | Different |
| 6 | Move time calculation | Calculated from the difference of ServerMove timestamps, with an added note that most of the calculation uses server timestamps | It is the difference of client timestamps (CMC.cpp:9776, 12269). The first sentence of the documentation agrees; the added sentence conflicts with it and is ambiguous | Different |
| 7 | Expiry check | Discarded if the time difference is too large | Rejected if the timestamp is at or below one already processed, or if the difference is too small (CMC.cpp:9423-9432). A very large difference is treated as before or after a timestamp reset; it is accepted only if the difference is negative and enough time has passed since the last reset, and rejected otherwise (CMC.cpp:9397-9419). The documentation sentence can be read in more than one way | Different |
| 8 | Number of correction RPCs | Several RPCs can be called | Only one branch runs per call (CMC.cpp:10818-10890). ClientAdjustRotation, named in the documentation, does not exist in the source | Different |
| 9 | When corrections are sent | Sent at the end of the server tick | Same (LevelTick.cpp:1658), but once per connection per frame, for a single slot only (ND.cpp:6044-6049, CMC.cpp:10196-10200, 10233-10234) | Missing detail |
| 10 | Combining moves | Similar moves in the buffer are combined | Checked only between one pending move and the new move (CMC.cpp:8725-8744) | Missing detail |
| 11 | Rate-limited corrections | Not mentioned | A validation result that could not be sent is also cleared (CMC.cpp:10894-10896) | Not documented |
| 12 | Threshold for large corrections | Not mentioned | 0.05 s if the error exceeds 15 cm or the movement mode differs (CMC.cpp:693-694, 10302, 10310, 10809-10811) | Not documented |
| 13 | Moves subject to validation | Not mentioned | Only NewMove is validated (CMC.cpp:9816-9818) | Not documented |
| 14 | Ack send limit | Not mentioned | Acks are also limited to one per 0.1 s (CMC.cpp:691, 10792) | Not documented |
| 15 | Saved move limit | Not mentioned | All saved moves are discarded when the count reaches 96 (CMC.cpp:12017, 12097-12106) | Not documented |
| 16 | Forced server update | Not mentioned | The server advances the character if moves do not arrive for a long time (PC.cpp:5215, CMC.cpp:8526) | Not documented |
| 17 | Listen server behavior | Not mentioned | Direct movement of the host character (CMC.cpp:6240-6243), connection tick limit (ND.cpp:4947-4965), smoothing on the host screen (CMC.cpp:10453-10457) | Not documented |
| 18 | Validation in the same frame | (Engine comment) The latest validation received in the same frame is not blocked (CMC.cpp:9947-9948) | Comparing a float (CMC.h:3226) with a double (World.h:1686) hits the 1.8 ms limit (GNM.cpp:157, BaseGame.ini:26) even within the same frame, so the function returns without validation (CMC.cpp:9950-9955). Measured: 326/326 during tool development (6 runs), 69,944/69,944 in the main measurement (165 runs) | Comment vs. code |
| 19 | Correction and ack in the same frame | Not mentioned | If the client, in the frame where it processed a correction (CMC.cpp:10977, 11011-11020, 11068), processes an ack for a newer move (CMC.cpp:11321-11332; deletion in AckMove, CMC.cpp:12193-12201), saved moves up to that move are deleted and are left out of the replay (CMC.cpp:8425-8450). The server times ack and correction sends with different variables (CMC.h:662, 666; CMC.cpp:10792-10794, 10814-10816), whose header comments are identical (CMC.h:660, 664). Measured: 101 of 36,901 replay frames (post-hoc analysis after the main measurement) | Not documented |

Types: Different 7, Not documented 8, Missing detail 3, Comment vs. code 1.

---

## 한국어 원문 (연구 보고서 부록 A)

파일은 UE 5.5.4 `Engine/Source/Runtime/Engine/` 아래다. CMC.cpp = Private/Components/CharacterMovementComponent.cpp, CMC.h = Classes/GameFramework/CharacterMovementComponent.h, GNM.cpp = Private/GameNetworkManager.cpp, ND.cpp = Private/NetDriver.cpp, PC.cpp = Private/PlayerController.cpp, LevelTick.cpp = Private/LevelTick.cpp, World.h = Classes/Engine/World.h이고, BaseGame.ini는 Engine/Config/ 아래다.

| 항목 | 5.5 문서 | 5.5.4 소스(경로:줄) | 유형 |
|---|---|---|---|
| 1. 보정 판정 | 오차가 보정할 만큼 큰지 본다 | 이동 모드가 다르면 위치와 무관하게 보정한다(CMC.cpp:10299-10303). 위치 기준은 3.0cm²(BaseGame.ini:24, GNM.cpp:164-167) | 세부 누락 |
| 2. 보정 간격 | ClientErrorUpdateRateLimit가 최소 지연을 정한다 | 기본값 0(BaseGame.ini:39). 오차 검사 진입에 쓰인다(CMC.cpp:9950-9957, GNM.cpp:153-155). 전송 간격은 NetworkMinTimeBetweenClientAdjustments 0.1초(CMC.cpp:692, 10809-10814) | 다름 |
| 3. WithinUpdateDelayBounds 반환값 | false면 보정을 내지 않는다 | true면 오차 검사 없이 반환한다(CMC.cpp:9953-9956). 기준 시각은 마지막 보정 결정 시각(CMC.cpp:10196) | 다름 |
| 4. 손실된 이동 | 다시 보내져 평가된다 | 중요한 이동 중 가장 오래된 하나만 다시 보낸다(CMC.cpp:8696-8710, 12565-12593) | 다름 |
| 5. 손실과 보정 | 이동이 떨어지면 보정이 필요하다 | 빠진 구간을 다음 이동의 입력으로 메운다. 주석의 목적이 보정 방지다(CMC.cpp:12267-12269) | 다름 |
| 6. 이동 시간 계산 | ServerMove 타임스탬프의 차이로 계산한다고 적고, 계산의 대부분은 서버 타임스탬프로 한다고 덧붙인다 | 클라이언트 타임스탬프 차이다(CMC.cpp:9776, 12269). 문서의 앞 문장은 이와 같고, 덧붙인 문장이 엇갈려 모호하다 | 다름 |
| 7. 만료 판정 | 시각 차이가 너무 크면 버린다 | 이미 처리한 타임스탬프 이하이거나 차이가 너무 작으면 거부한다(CMC.cpp:9423-9432). 차이가 아주 크면 타임스탬프 리셋 전후로 보고, 차이가 음수이고 직전 리셋 뒤 충분히 지났을 때만 받아들이며 나머지는 거부한다(CMC.cpp:9397-9419). 문서 문장의 뜻이 모호할 수 있다 | 다름 |
| 8. 보정 RPC 수 | 여러 RPC를 부를 수 있다 | 호출 한 번에 한 분기만 실행한다(CMC.cpp:10818-10890). 문서의 ClientAdjustRotation은 소스에 없다 | 다름 |
| 9. 보정 전송 시점 | 서버 틱 끝에 보낸다 | 같다(LevelTick.cpp:1658). 다만 연결당 프레임에 한 번, 칸 하나만 대상이다(ND.cpp:6044-6049, CMC.cpp:10196-10200, 10233-10234) | 세부 누락 |
| 10. 이동 결합 | 버퍼의 비슷한 이동을 합친다 | 보류된 이동 하나와 새 이동 사이에서만 검사한다(CMC.cpp:8725-8744) | 세부 누락 |
| 11. 제한에 걸린 보정 | 언급 없음 | 보내지 못한 판정도 지운다(CMC.cpp:10894-10896) | 문서에 없음 |
| 12. 큰 보정의 임계값 | 언급 없음 | 15cm 초과 또는 이동 모드 차이면 0.05초(CMC.cpp:693-694, 10302, 10310, 10809-10811) | 문서에 없음 |
| 13. 판정 대상 이동 | 언급 없음 | NewMove만 판정한다(CMC.cpp:9816-9818) | 문서에 없음 |
| 14. ack 전송 제한 | 언급 없음 | ack도 0.1초 제한을 받는다(CMC.cpp:691, 10792) | 문서에 없음 |
| 15. 저장 이동 한도 | 언급 없음 | 96개에 닿으면 모두 버린다(CMC.cpp:12017, 12097-12106) | 문서에 없음 |
| 16. 서버의 강제 진행 | 언급 없음 | 이동이 오래 안 오면 서버가 진행한다(PC.cpp:5215, CMC.cpp:8526) | 문서에 없음 |
| 17. 리슨 서버 동작 | 언급 없음 | 호스트 캐릭터 직접 이동(CMC.cpp:6240-6243), 연결 틱 제한(ND.cpp:4947-4965), 호스트 화면 스무딩(CMC.cpp:10453-10457) | 문서에 없음 |
| 18. 같은 프레임의 판정 | (엔진 주석) 같은 프레임의 최신 판정은 막지 않는다(CMC.cpp:9947-9948) | float(CMC.h:3226)와 double(World.h:1686) 비교로 같은 프레임에도 1.8ms 제한(GNM.cpp:157, BaseGame.ini:26)에 걸려 판정 없이 반환한다(CMC.cpp:9950-9955). 실측: 도구 개발 단계 326/326(회차 6개), 본 측정 69,944/69,944(회차 165개) | 주석과 코드 |
| 19. 같은 프레임의 보정과 ack | 언급 없음 | 클라이언트가 보정(CMC.cpp:10977, 11011-11020, 11068)을 처리한 프레임에 더 새 이동의 ack(CMC.cpp:11321-11332, 지우는 곳은 AckMove CMC.cpp:12193-12201)를 처리하면, 그 이동까지의 저장 이동이 지워져 재실행(CMC.cpp:8425-8450)에서 빠진다. 서버는 ack와 보정의 전송 시각을 다른 변수로 잰다(CMC.h:662, 666, CMC.cpp:10792-10794, 10814-10816). 두 변수의 주석은 같다(CMC.h:660, 664). 실측: 재실행 프레임 36,901개 중 101개(본 측정 뒤 사후 분석) | 문서에 없음 |

유형: 다름 7, 문서에 없음 8, 세부 누락 3, 주석과 코드 1. 19번은 본 측정 뒤 기록에서 찾았다.
