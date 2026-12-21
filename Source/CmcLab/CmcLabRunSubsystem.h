#pragma once

#include "CoreMinimal.h"
#include "Containers/Ticker.h"
#include "Engine/EngineBaseTypes.h"
#include "Subsystems/GameInstanceSubsystem.h"
#include "CmcLabInputSequence.h"
#include "CmcLabTable.h"
#include "CmcLabRows.h"
#include "CmcLabRunSubsystem.generated.h"

class APawn;
class UCmcLabSettings;
class UNetDriver;
struct IConsoleCommand;

enum class ECmcRole : uint8 { None, Host, Client };
enum class ECmcPhase : uint8 { Wait, Warmup, Trial, Post };

namespace CmcLabExit
{
	constexpr uint8 StartTimeout = 10;
	constexpr uint8 PeerLost = 11;
	constexpr uint8 BadConfig = 12;
	constexpr uint8 FlushFailed = 13;
}

/** S3 표. 그 프로세스 역할의 표만 등록되고 나머지는 nullptr이다. AddRow는 nullptr을 건너뛴다. */
struct FCmcMoveTables
{
	TCmcTable<FCmcSrvMoveRow>* SrvMove = nullptr;
	TCmcTable<FCmcSrvJudgeRow>* SrvJudge = nullptr;
	TCmcTable<FCmcSrvSendRow>* SrvSend = nullptr;
	TCmcTable<FCmcSrvForceRow>* SrvForce = nullptr;
	TCmcTable<FCmcCliSendRow>* CliSend = nullptr;
	TCmcTable<FCmcCliRespRow>* CliResp = nullptr;
	TCmcTable<FCmcCliAdjustRow>* CliAdjust = nullptr;
	TCmcTable<FCmcCliReplayRow>* CliReplay = nullptr;
};

/** 기준 폰 표. 기준 폰 회차에서만 등록한다. 이때 S3 표는 등록하지 않는다. */
struct FCmcBaselineTables
{
	TCmcTable<FCmcBaseCliSendRow>* CliSend = nullptr;
	TCmcTable<FCmcBaseSrvApplyRow>* SrvApply = nullptr;
	TCmcTable<FCmcBaseCliRecvRow>* CliRecv = nullptr;
};

UCLASS()
class UCmcLabRunSubsystem : public UGameInstanceSubsystem
{
	GENERATED_BODY()

public:
	virtual bool ShouldCreateSubsystem(UObject* Outer) const override;
	virtual void Initialize(FSubsystemCollectionBase& Collection) override;
	virtual void Deinitialize() override;

	/** S3~S5의 진입점. RowsPerSecond로 Reserve한다. */
	template <typename RowT>
	TCmcTable<RowT>* RegisterTable(const TCHAR* Name, double RowsPerSecond)
	{
		TUniquePtr<TCmcTable<RowT>> Owned = MakeUnique<TCmcTable<RowT>>(Name, ReserveRowsFor(RowsPerSecond));
		TCmcTable<RowT>* Table = Owned.Get();
		Tables.Add(MoveTemp(Owned));
		return Table;
	}

	template <typename RowT>
	void AddRow(TCmcTable<RowT>* Table, const RowT& Row)
	{
		if (Table && IsRecording())
		{
			Table->Add(MakeHead(FPlatformTime::Seconds()), Row);
		}
	}

	bool IsRecording() const { return Role != ECmcRole::None && !bFlushed; }
	ECmcRole GetRole() const { return Role; }
	ECmcPhase GetPhase() const { return Phase; }
	const FCmcMoveTables& GetMoveTables() const { return MoveTables; }
	const FCmcBaselineTables& GetBaselineTables() const { return BaselineTables; }
	TCmcTable<FCmcSrvInjectRow>* GetInjectTable() const { return SrvInjectTable; }
	TCmcTable<FCmcCliInputRow>* GetInputTable() const { return CliInputTable; }
	const FCmcInputSequence& GetInputSequence() const { return InputSequence; }

	bool IsInputRecording() const { return bInputRecording; }
	/** PostProcessInput에서 부른다. Pending은 월드 입력 벡터다. */
	void AddRecordedInput(double WorldS, const FVector& Pending, float YawDeg);
	/** 켜져 있을 때만 저장한다. stop 명령과 ClientEndTrial이 부른다. */
	void StopInputRecording();

	void AddEvent(const TCHAR* Event, double Value = 0.0);
	void MarkWarmup();
	/** Event 행을 남기고 phase를 trial로 바꾼다. Event 전에 로그 표시를 찍는다. */
	void MarkTrialStart(const TCHAR* Event, double Value);
	void MarkTrialEnd(const TCHAR* Event, double Value);
	void CaptureRunInfo(APawn* TrialPawn);

	/** ExitCode가 0이면 정상 종료, 아니면 저장 후 강제 종료. */
	void SetDeadline(double Seconds, const TCHAR* Reason, uint8 ExitCode);
	bool Flush();
	void ExitClean();
	void FailAndExit(uint8 ExitCode, const TCHAR* Reason);

private:
	bool ApplyCommandLine(UCmcLabSettings& Settings, FString& OutError);
	bool ValidateLabSettings(const UCmcLabSettings& Settings, FString& OutError);
	void OnRecordCommand(const TArray<FString>& Args);
	FString DumpSettings(const UCmcLabSettings& Settings) const;
	bool TryResolveRole(UWorld& World);
	void RegisterMoveTables();
	void OnWorldPreActorTick(UWorld* World, ELevelTick TickType, float DeltaSeconds);
	void OnWorldPostActorTick(UWorld* World, ELevelTick TickType, float DeltaSeconds);
	void SampleNet(UWorld& World);
	bool TickWatchdog(float DeltaTime);
	void OnNetworkFailure(UWorld* World, UNetDriver* Driver, ENetworkFailure::Type Type, const FString& Error);
	void OnTravelFailure(UWorld* World, ETravelFailure::Type Type, const FString& Error);
	FCmcRowHead MakeHead(double QpcS) const;
	int32 ReserveRowsFor(double RowsPerSecond) const;
	const TCHAR* RoleName() const;
	const TCHAR* PhaseName() const;
	bool WriteMeta(bool bTablesOk) const;

	TArray<TUniquePtr<FCmcTableBase>> Tables;
	TCmcTable<FCmcFrameRow>* FrameTable = nullptr;
	TCmcTable<FCmcNetRow>* NetTable = nullptr;
	TCmcTable<FCmcEventRow>* EventTable = nullptr;
	TCmcTable<FCmcRunInfoRow>* RunInfoTable = nullptr;
	FCmcMoveTables MoveTables;
	FCmcBaselineTables BaselineTables;
	TCmcTable<FCmcCliPoseRow>* CliPoseTable = nullptr;
	TCmcTable<FCmcSrvInjectRow>* SrvInjectTable = nullptr;
	TCmcTable<FCmcCliInputRow>* CliInputTable = nullptr;

	FCmcInputSequence InputSequence;
	FCmcInputSequence RecordedInput;
	FString RecordFileName;
	double RecordStartWorldS = -1.0;
	bool bInputRecording = false;
	IConsoleCommand* RecordCommand = nullptr;

	ECmcRole Role = ECmcRole::None;
	ECmcPhase Phase = ECmcPhase::Wait;
	FString OutputDir;
	TArray<FString> Warnings;
	double LastFrameQpc = 0.0;
	double NextNetSampleQpc = 0.0;
	double DeadlineQpc = 0.0;
	const TCHAR* DeadlineReason = TEXT("");
	uint8 DeadlineExitCode = 0;
	bool bFlushed = false;
	bool bFlushOk = false;
	bool bExiting = false;

	FDelegateHandle WorldTickHandle, WorldPostTickHandle, NetFailureHandle, TravelFailureHandle;
	FTSTicker::FDelegateHandle WatchdogHandle;
};
