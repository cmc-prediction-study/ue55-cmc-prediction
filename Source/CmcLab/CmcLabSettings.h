#pragma once

#include "CoreMinimal.h"
#include "Engine/DeveloperSettings.h"
#include "CmcLabSettings.generated.h"

UENUM()
enum class ECmcInjectMode : uint8 { None, Sustained, Pulse };

UENUM()
enum class ECmcPawnType : uint8 { Character, Baseline };

/** 값은 Config/DefaultGame.ini로, 실행마다는 -CmcLab.<이름>=<값>으로 덮어쓴다. 파싱은 UCmcLabRunSubsystem 한 곳이다. */
UCLASS(config=Game, defaultconfig, meta=(DisplayName="CmcLab"))
class UCmcLabSettings : public UDeveloperSettings
{
	GENERATED_BODY()

public:
	UPROPERTY(Config, EditAnywhere, Category="Trial", meta=(ForceUnits="s"))
	float WarmupSeconds = 5.f;

	UPROPERTY(Config, EditAnywhere, Category="Trial", meta=(ForceUnits="s"))
	float TrialSeconds = 30.f;

	UPROPERTY(Config, EditAnywhere, Category="Trial", meta=(ForceUnits="s"))
	float StartTimeoutSeconds = 180.f;

	UPROPERTY(Config, EditAnywhere, Category="Trial", meta=(ForceUnits="s"))
	float FlushTimeoutSeconds = 30.f;

	/** 호스트가 저장 뒤 ClientAckFlushed가 지연 큐를 떠나길 기다리는 상한. 편도 PktLag보다 커야 한다. */
	UPROPERTY(Config, EditAnywhere, Category="Trial", meta=(ForceUnits="s"))
	float ExitLingerSeconds = 1.f;

	UPROPERTY(Config, EditAnywhere, Category="Trial", meta=(ForceUnits="s"))
	float NetSampleSeconds = 1.f;

	/** 상대 경로면 프로젝트 폴더 기준이다. */
	UPROPERTY(Config, EditAnywhere, Category="Trial")
	FString OutputRoot = TEXT("Runs");

	/** 비면 시각으로 만든다. 명령줄 전용이다. */
	UPROPERTY(Transient)
	FString RunId;

	/** 서버 CMC의 NetworkMinTimeBetweenClientAdjustments. 음수면 엔진 값을 그대로 둔다. */
	UPROPERTY(Config, EditAnywhere, Category="Variables", meta=(ForceUnits="s"))
	float AdjustmentIntervalOverride = -1.f;

	/** 끄면 CMC 오버라이드가 Super만 부르고 S3 표를 등록하지 않는다. 계측 부하 비교용이다. */
	UPROPERTY(Config, EditAnywhere, Category="Instrument")
	bool InstrumentEnabled = true;

	/** 검증 전용. 0보다 크면 클라이언트가 시행 중 이 간격(초)마다 전진·후진을 뒤집는다. 입력 재생과 동시에 켜면 코드 12다. */
	UPROPERTY(Config, EditAnywhere, Category="Instrument", meta=(ForceUnits="s"))
	float TestInputPeriodSeconds = 0.f;

	/** 서버 CMC의 MaxWalkSpeed만 바꾼다. 아래 숫자의 기본값은 "꺼짐"이고 실제 값은 인자로 준다. */
	UPROPERTY(Config, EditAnywhere, Category="Inject")
	ECmcInjectMode InjectMode = ECmcInjectMode::None;

	/** 런타임 기준값에 더한다. 부호 있음. */
	UPROPERTY(Config, EditAnywhere, Category="Inject", meta=(ForceUnits="cm/s"))
	float InjectDeltaSpeed = 0.f;

	/** 시행 시작(trial_start_send) 기준. */
	UPROPERTY(Config, EditAnywhere, Category="Inject", meta=(ForceUnits="s"))
	float InjectStartSeconds = 0.f;

	/** Pulse 한 번의 길이. */
	UPROPERTY(Config, EditAnywhere, Category="Inject", meta=(ForceUnits="s"))
	float InjectDurationSeconds = 0.f;

	/** Pulse 시작 간격. InjectCount가 2 이상일 때 InjectDurationSeconds보다 커야 한다. */
	UPROPERTY(Config, EditAnywhere, Category="Inject", meta=(ForceUnits="s"))
	float InjectPeriodSeconds = 0.f;

	UPROPERTY(Config, EditAnywhere, Category="Inject")
	int32 InjectCount = 0;

	/** 바닥 검사에 쓰는 시행 길이의 하한. 30초 검증 회차도 본 측정 길이로 검사한다. */
	UPROPERTY(Config, EditAnywhere, Category="Inject", meta=(ForceUnits="s"))
	float FloorCheckSeconds = 60.f;

	/** 재생할 입력 파일. 상대 경로면 프로젝트 폴더 기준이다. 비어 있으면 재생하지 않고 매핑 컨텍스트를 붙인다. */
	UPROPERTY(Config, EditAnywhere, Category="Input")
	FString InputFile;

	/** 켜야 cmclab.RecordInput이 동작한다. 녹화 회차 전용이다. */
	UPROPERTY(Config, EditAnywhere, Category="Input")
	bool RecordEnabled = false;

	/** 이 좌표에 가장 가까운 PlayerStart를 쓴다. 허용 거리 밖이면 코드 12다. */
	UPROPERTY(Config, EditAnywhere, Category="Start", meta=(ForceUnits="cm"))
	float StartSpotX = 0.f;

	UPROPERTY(Config, EditAnywhere, Category="Start", meta=(ForceUnits="cm"))
	float StartSpotY = 3000.f;

	UPROPERTY(Config, EditAnywhere, Category="Start", meta=(ForceUnits="cm"))
	float StartSpotToleranceCm = 100.f;

	/** Baseline은 CMC 없는 기준 폰이다. 주입, 녹화, 보정 간격 덮어쓰기와 함께 쓰면 코드 12다. */
	UPROPERTY(Config, EditAnywhere, Category="Pawn")
	ECmcPawnType PawnType = ECmcPawnType::Character;
};
