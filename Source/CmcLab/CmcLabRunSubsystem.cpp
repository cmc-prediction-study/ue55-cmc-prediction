#include "CmcLabRunSubsystem.h"
#include "CmcLab.h"
#include "CmcLabBaselinePawn.h"
#include "CmcLabSettings.h"
#include "Components/CapsuleComponent.h"
#include "Dom/JsonObject.h"
#include "Engine/Engine.h"
#include "Engine/GameInstance.h"
#include "Engine/NetConnection.h"
#include "Engine/NetDriver.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/Character.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/GameNetworkManager.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/PlayerState.h"
#include "HAL/FileManager.h"
#include "HAL/IConsoleManager.h"
#include "Misc/CommandLine.h"
#include "Misc/DateTime.h"
#include "Misc/EngineVersion.h"
#include "Misc/Paths.h"
#include "Serialization/JsonSerializer.h"
#include "UObject/UnrealType.h"

namespace
{
	const TCHAR* const SwitchPrefix = TEXT("CmcLab.");
	constexpr double FrameRowsPerSecond = 240.0;	// 상한 값이 아니라 Reserve 크기다. 넘으면 경고만 남는다.
	constexpr double ReserveMarginSeconds = 30.0;
	constexpr double SrvMoveRowsPerSecond = 240.0;
	constexpr double SrvJudgeRowsPerSecond = 120.0;
	constexpr double SrvForceRowsPerSecond = 5.0;
	constexpr double CliSendRowsPerSecond = 360.0;
	constexpr double CliResponseRowsPerSecond = 40.0;
	constexpr double InjectRowsPerSecond = 1.0;

	const UNetConnection* FindConnection(const UNetDriver* Driver)
	{
		if (!Driver)
		{
			return nullptr;
		}
		if (Driver->ServerConnection)
		{
			return Driver->ServerConnection;
		}
		return Driver->ClientConnections.Num() > 0 ? Driver->ClientConnections[0].Get() : nullptr;
	}
}

bool UCmcLabRunSubsystem::ShouldCreateSubsystem(UObject* Outer) const
{
	// -game 실행에서만 동작한다. 에디터의 PIE에는 끼어들지 않는다.
	return !GIsEditor;
}

void UCmcLabRunSubsystem::Initialize(FSubsystemCollectionBase& Collection)
{
	Super::Initialize(Collection);

	UCmcLabSettings& Settings = *GetMutableDefault<UCmcLabSettings>();
	FString Error;
	if (!ApplyCommandLine(Settings, Error))
	{
		UE_LOG(LogCmcLab, Error, TEXT("Bad command line: %s"), *Error);
		FailAndExit(CmcLabExit::BadConfig, TEXT("bad_config"));
		return;
	}

	if (Settings.RunId.IsEmpty())
	{
		Settings.RunId = FDateTime::Now().ToString(TEXT("adhoc_%Y%m%d_%H%M%S"));
	}
	const FString Root = FPaths::IsRelative(Settings.OutputRoot)
		? FPaths::Combine(FPaths::ProjectDir(), Settings.OutputRoot) : Settings.OutputRoot;
	OutputDir = FPaths::ConvertRelativePathToFull(FPaths::Combine(Root, Settings.RunId));
	IFileManager::Get().MakeDirectory(*OutputDir, /*Tree=*/true);

	SetDeadline(Settings.StartTimeoutSeconds, TEXT("start_timeout"), CmcLabExit::StartTimeout);
	WorldTickHandle = FWorldDelegates::OnWorldPreActorTick.AddUObject(this, &ThisClass::OnWorldPreActorTick);
	WorldPostTickHandle = FWorldDelegates::OnWorldPostActorTick.AddUObject(this, &ThisClass::OnWorldPostActorTick);
	NetFailureHandle = GEngine->OnNetworkFailure().AddUObject(this, &ThisClass::OnNetworkFailure);
	TravelFailureHandle = GEngine->OnTravelFailure().AddUObject(this, &ThisClass::OnTravelFailure);
	WatchdogHandle = FTSTicker::GetCoreTicker().AddTicker(FTickerDelegate::CreateUObject(this, &ThisClass::TickWatchdog), 0.25f);
	RecordCommand = IConsoleManager::Get().RegisterConsoleCommand(TEXT("cmclab.RecordInput"),
		TEXT("start <file> | stop [<file>]. Saved under Inputs/. Needs -CmcLab.RecordEnabled=1."),
		FConsoleCommandWithArgsDelegate::CreateUObject(this, &ThisClass::OnRecordCommand));
}

void UCmcLabRunSubsystem::Deinitialize()
{
	if (IsRecording())
	{
		// 창을 닫는 등 틀 밖에서 끝난 경우. 원인 분석용으로 남긴다. 판정은 종료 코드와 meta가 한다.
		Warnings.Add(TEXT("deinitialize_before_flush"));
		Flush();
	}
	FWorldDelegates::OnWorldPreActorTick.Remove(WorldTickHandle);
	FWorldDelegates::OnWorldPostActorTick.Remove(WorldPostTickHandle);
	if (GEngine)
	{
		GEngine->OnNetworkFailure().Remove(NetFailureHandle);
		GEngine->OnTravelFailure().Remove(TravelFailureHandle);
	}
	FTSTicker::RemoveTicker(WatchdogHandle);
	if (RecordCommand)
	{
		IConsoleManager::Get().UnregisterConsoleObject(RecordCommand);
	}
	Super::Deinitialize();
}

bool UCmcLabRunSubsystem::ApplyCommandLine(UCmcLabSettings& Settings, FString& OutError)
{
	TArray<FString> Tokens, Switches;
	FCommandLine::Parse(FCommandLine::Get(), Tokens, Switches);
	for (const FString& Switch : Switches)
	{
		if (!Switch.StartsWith(SwitchPrefix))
		{
			continue;
		}
		FString Key, Value;
		if (!Switch.Mid(FCString::Strlen(SwitchPrefix)).Split(TEXT("="), &Key, &Value))
		{
			OutError = FString::Printf(TEXT("%s has no value"), *Switch);
			return false;
		}
		FProperty* Property = UCmcLabSettings::StaticClass()->FindPropertyByName(FName(*Key));
		if (!Property || Property->GetOwnerClass() != UCmcLabSettings::StaticClass())
		{
			OutError = FString::Printf(TEXT("unknown key %s"), *Key);
			return false;
		}
		// ImportText는 숫자 속성에 "abc"를 줘도 실패를 돌려주지 않는다(s2_dev_abc에서 확인). 먼저 거른다.
		void* ValuePtr = Property->ContainerPtrToValuePtr<void>(&Settings);
		if ((Property->IsA<FNumericProperty>() && !Value.IsNumeric())
			|| !Property->ImportText_Direct(*Value, ValuePtr, &Settings, PPF_None))
		{
			OutError = FString::Printf(TEXT("cannot parse %s=%s"), *Key, *Value);
			return false;
		}
	}
	// SetTimer는 0 이하를 주면 타이머를 지우고, NetSampleSeconds는 Reserve의 분모다.
	if (Settings.WarmupSeconds <= 0.f || Settings.TrialSeconds <= 0.f || Settings.StartTimeoutSeconds <= 0.f
		|| Settings.FlushTimeoutSeconds <= 0.f || Settings.ExitLingerSeconds <= 0.f || Settings.NetSampleSeconds <= 0.f)
	{
		OutError = TEXT("all *Seconds settings must be positive");
		return false;
	}
	return ValidateLabSettings(Settings, OutError);
}

bool UCmcLabRunSubsystem::ValidateLabSettings(const UCmcLabSettings& S, FString& OutError)
{
	const bool bReplay = !S.InputFile.IsEmpty();
	if (S.PawnType == ECmcPawnType::Baseline
		&& (S.InjectMode != ECmcInjectMode::None || S.RecordEnabled || S.AdjustmentIntervalOverride >= 0.f))
	{
		OutError = TEXT("PawnType=Baseline has no CMC: Inject*, RecordEnabled and AdjustmentIntervalOverride do not apply");
		return false;
	}
	if (bReplay && S.TestInputPeriodSeconds > 0.f)
	{
		OutError = TEXT("InputFile and TestInputPeriodSeconds cannot be used together");
		return false;
	}
	if (bReplay && S.RecordEnabled)
	{
		OutError = TEXT("InputFile and RecordEnabled cannot be used together");
		return false;
	}
	if (S.InjectMode != ECmcInjectMode::None)
	{
		const bool bPulse = S.InjectMode == ECmcInjectMode::Pulse;
		const double LastEnd = bPulse ? S.InjectStartSeconds + (S.InjectCount - 1) * double(S.InjectPeriodSeconds) + S.InjectDurationSeconds
			: S.InjectStartSeconds;
		if (S.InjectDeltaSpeed == 0.f || S.InjectStartSeconds < 0.f || LastEnd >= S.TrialSeconds
			|| (bPulse && (S.InjectDurationSeconds <= 0.f || S.InjectCount < 1
				|| (S.InjectCount > 1 && S.InjectPeriodSeconds <= S.InjectDurationSeconds))))
		{
			OutError = TEXT("bad Inject* settings: need nonzero delta, start >= 0, Pulse duration > 0, count >= 1, period > duration, and the last step inside the trial");
			return false;
		}
	}
	if (bReplay)
	{
		const FString Path = FPaths::IsRelative(S.InputFile) ? FPaths::Combine(FPaths::ProjectDir(), S.InputFile) : S.InputFile;
		if (!InputSequence.Load(Path, OutError))
		{
			return false;
		}
		if (InputSequence.DurationS() < S.TrialSeconds)
		{
			OutError = FString::Printf(TEXT("%s is %.3f s, shorter than the trial"), *S.InputFile, InputSequence.DurationS());
			return false;
		}
	}
	return true;
}

FString UCmcLabRunSubsystem::DumpSettings(const UCmcLabSettings& Settings) const
{
	FString Out;
	for (TFieldIterator<FProperty> It(UCmcLabSettings::StaticClass(), EFieldIterationFlags::None); It; ++It)
	{
		FString Value;
		It->ExportTextItem_Direct(Value, It->ContainerPtrToValuePtr<void>(&Settings), nullptr, nullptr, PPF_None);
		Out.Appendf(TEXT("%s%s=%s"), Out.IsEmpty() ? TEXT("") : TEXT(";"), *It->GetName(), *Value);
	}
	return Out;
}

int32 UCmcLabRunSubsystem::ReserveRowsFor(double RowsPerSecond) const
{
	const UCmcLabSettings& S = *GetDefault<UCmcLabSettings>();
	// 시행당 한 행인 표(RowsPerSecond 0)도 첫 행에서 "Reserve 초과" 경고가 나지 않게 최소 1이다.
	return FMath::Max(1, FMath::CeilToInt32(RowsPerSecond * (ReserveMarginSeconds + S.WarmupSeconds + S.TrialSeconds + S.FlushTimeoutSeconds)));
}

bool UCmcLabRunSubsystem::TryResolveRole(UWorld& World)
{
	if (!World.HasBegunPlay() || !World.GetNetDriver())
	{
		return false;
	}
	const ENetMode NetMode = World.GetNetMode();
	if (NetMode != NM_ListenServer && NetMode != NM_Client)
	{
		return false;
	}
	Role = NetMode == NM_ListenServer ? ECmcRole::Host : ECmcRole::Client;
	FrameTable = RegisterTable<FCmcFrameRow>(TEXT("frame"), FrameRowsPerSecond);
	NetTable = RegisterTable<FCmcNetRow>(TEXT("net"), 1.0 / GetDefault<UCmcLabSettings>()->NetSampleSeconds);
	EventTable = RegisterTable<FCmcEventRow>(TEXT("event"), 1.0);
	RunInfoTable = RegisterTable<FCmcRunInfoRow>(TEXT("run_info"), 0.0);
	// 주입과 입력 기록은 조건 자체의 기록이라 계측을 꺼도 등록한다.
	if (Role == ECmcRole::Host)
	{
		SrvInjectTable = RegisterTable<FCmcSrvInjectRow>(TEXT("srv_inject"), InjectRowsPerSecond);
	}
	else if (!InputSequence.IsEmpty())
	{
		CliInputTable = RegisterTable<FCmcCliInputRow>(TEXT("cli_input"), FrameRowsPerSecond);
	}
	RegisterMoveTables();
	AddEvent(TEXT("map_ready"));
	return true;
}

void UCmcLabRunSubsystem::RegisterMoveTables()
{
	const UCmcLabSettings& Settings = *GetDefault<UCmcLabSettings>();
	if (!Settings.InstrumentEnabled)
	{
		return;
	}
	if (Role == ECmcRole::Client)
	{
		CliPoseTable = RegisterTable<FCmcCliPoseRow>(TEXT("cli_pose"), FrameRowsPerSecond);
	}
	if (Settings.PawnType == ECmcPawnType::Baseline)
	{
		// S3 표는 등록하지 않는다. 분석은 manifest.predict로 기준 폰 회차를 알아본다(data_schema.md).
		if (Role == ECmcRole::Host)
		{
			BaselineTables.SrvApply = RegisterTable<FCmcBaseSrvApplyRow>(TEXT("base_srv_apply"), FrameRowsPerSecond);
		}
		else
		{
			BaselineTables.CliSend = RegisterTable<FCmcBaseCliSendRow>(TEXT("base_cli_send"), FrameRowsPerSecond);
			BaselineTables.CliRecv = RegisterTable<FCmcBaseCliRecvRow>(TEXT("base_cli_recv"), FrameRowsPerSecond);
		}
		return;
	}
	if (Role == ECmcRole::Host)
	{
		MoveTables.SrvMove = RegisterTable<FCmcSrvMoveRow>(TEXT("srv_move"), SrvMoveRowsPerSecond);
		MoveTables.SrvJudge = RegisterTable<FCmcSrvJudgeRow>(TEXT("srv_judge"), SrvJudgeRowsPerSecond);
		MoveTables.SrvSend = RegisterTable<FCmcSrvSendRow>(TEXT("srv_send"), FrameRowsPerSecond);
		MoveTables.SrvForce = RegisterTable<FCmcSrvForceRow>(TEXT("srv_force"), SrvForceRowsPerSecond);
	}
	else
	{
		MoveTables.CliSend = RegisterTable<FCmcCliSendRow>(TEXT("cli_send"), CliSendRowsPerSecond);
		MoveTables.CliResp = RegisterTable<FCmcCliRespRow>(TEXT("cli_resp"), CliResponseRowsPerSecond);
		MoveTables.CliAdjust = RegisterTable<FCmcCliAdjustRow>(TEXT("cli_adjust"), CliResponseRowsPerSecond);
		MoveTables.CliReplay = RegisterTable<FCmcCliReplayRow>(TEXT("cli_replay"), CliResponseRowsPerSecond);
	}
}

FCmcRowHead UCmcLabRunSubsystem::MakeHead(double QpcS) const
{
	const UWorld* World = GetGameInstance()->GetWorld();
	return {QpcS, World ? World->GetTimeSeconds() : -1.0, GFrameCounter};
}

void UCmcLabRunSubsystem::OnWorldPreActorTick(UWorld* World, ELevelTick TickType, float DeltaSeconds)
{
	if (World != GetGameInstance()->GetWorld() || bFlushed)
	{
		return;
	}
	if (Role == ECmcRole::None && !TryResolveRole(*World))
	{
		return;
	}
	const double Now = FPlatformTime::Seconds();
	FrameTable->Add(MakeHead(Now), FCmcFrameRow{DeltaSeconds, LastFrameQpc > 0.0 ? Now - LastFrameQpc : 0.0, PhaseName()});
	LastFrameQpc = Now;

	if (Now >= NextNetSampleQpc)
	{
		NextNetSampleQpc = Now + GetDefault<UCmcLabSettings>()->NetSampleSeconds;
		SampleNet(*World);
	}
}

void UCmcLabRunSubsystem::OnWorldPostActorTick(UWorld* World, ELevelTick TickType, float DeltaSeconds)
{
	if (!CliPoseTable || World != GetGameInstance()->GetWorld() || bFlushed)
	{
		return;
	}
	const APlayerController* PC = GEngine->GetFirstLocalPlayerController(World);
	const APawn* Pawn = PC ? PC->GetPawn() : nullptr;
	if (!Pawn)
	{
		return;
	}
	FCmcCliPoseRow Row;
	Row.PawnType = GetDefault<UCmcLabSettings>()->PawnType == ECmcPawnType::Baseline ? TEXT("baseline") : TEXT("character");
	Row.Loc = Pawn->GetActorLocation();
	Row.Vel = Pawn->GetVelocity();
	AddRow(CliPoseTable, Row);
}

void UCmcLabRunSubsystem::SampleNet(UWorld& World)
{
	const UNetConnection* Connection = FindConnection(World.GetNetDriver());
	if (!Connection || !Connection->PlayerController || !Connection->PlayerController->PlayerState)
	{
		return;
	}
	const float Exact = Connection->PlayerController->PlayerState->ExactPing;
	AddRow(NetTable, FCmcNetRow{Exact, Connection->AvgLag, FMath::TruncToInt(Exact), PhaseName()});
}

void UCmcLabRunSubsystem::AddEvent(const TCHAR* Event, double Value)
{
	AddRow(EventTable, FCmcEventRow{Event, Value});
}

void UCmcLabRunSubsystem::MarkWarmup()
{
	Phase = ECmcPhase::Warmup;
}

void UCmcLabRunSubsystem::MarkTrialStart(const TCHAR* Event, double Value)
{
	UE_LOG(LogCmcLab, Log, TEXT("CmcLab trial begin"));	// 시행 앞 표시. 시행 중 로그 줄 수를 세는 기준이다.
	Phase = ECmcPhase::Trial;
	AddEvent(Event, Value);
	const UCmcLabSettings& S = *GetDefault<UCmcLabSettings>();
	SetDeadline(S.TrialSeconds + S.FlushTimeoutSeconds, TEXT("trial_end_timeout"), CmcLabExit::PeerLost);
}

void UCmcLabRunSubsystem::MarkTrialEnd(const TCHAR* Event, double Value)
{
	AddEvent(Event, Value);
	Phase = ECmcPhase::Post;
	UE_LOG(LogCmcLab, Log, TEXT("CmcLab trial end"));
}

void UCmcLabRunSubsystem::CaptureRunInfo(APawn* TrialPawn)
{
	UWorld* World = GetGameInstance()->GetWorld();
	const UCmcLabSettings& Settings = *GetDefault<UCmcLabSettings>();
	const UNetDriver* Driver = World->GetNetDriver();
	const UNetConnection* Connection = FindConnection(Driver);
	const APlayerController* LocalPC = GEngine->GetFirstLocalPlayerController(World);
	const IConsoleVariable* VSync = IConsoleManager::Get().FindConsoleVariable(TEXT("r.VSync"));

	FCmcRunInfoRow Row;
	Row.RunId = Settings.RunId;
	Row.PawnType = Settings.PawnType == ECmcPawnType::Baseline ? TEXT("Baseline") : TEXT("Character");
	Row.Settings = DumpSettings(Settings);
	Row.EngineVersion = FEngineVersion::Current().ToString();
	Row.CommandLine = FCommandLine::Get();
	Row.MaxFps = GEngine->GetMaxFPS();
	Row.VSync = VSync ? VSync->GetFloat() : -1.f;
	Row.MaxPositionErrorSquared = GetDefault<AGameNetworkManager>()->MAXPOSITIONERRORSQUARED;
	Row.NetSpeed = Connection ? Connection->CurrentNetSpeed : 0;
	Row.bIris = Driver->IsUsingIrisReplication();
#if DO_ENABLE_NET_TEST
	Row.PktLagMs = Driver->PacketSimulationSettings.PktLag;
	Row.PktLossPct = Driver->PacketSimulationSettings.PktLoss;
#endif
	Row.bLocalHasPawn = LocalPC && LocalPC->GetPawnOrSpectator() != nullptr;
	Row.LocalPawn = LocalPC ? GetNameSafe(LocalPC->GetPawnOrSpectator()) : TEXT("");
	Row.ViewTarget = LocalPC ? GetNameSafe(LocalPC->GetViewTarget()) : TEXT("");
	for (TActorIterator<APawn> It(World); It; ++It)
	{
		++Row.PawnsInWorld;
	}
	if (const ACharacter* Character = Cast<ACharacter>(TrialPawn))
	{
		const UCharacterMovementComponent* Move = Character->GetCharacterMovement();
		Row.PawnClass = Character->GetClass()->GetName();
		Row.CmcClass = Move->GetClass()->GetName();
		Row.AdjustmentInterval = Move->NetworkMinTimeBetweenClientAdjustments;
		Row.AdjustmentIntervalLarge = Move->NetworkMinTimeBetweenClientAdjustmentsLargeCorrection;
		Row.LargeCorrectionDistance = Move->NetworkLargeClientCorrectionDistance;
		Row.MaxWalkSpeed = Move->MaxWalkSpeed;
		Row.MaxAcceleration = Move->MaxAcceleration;
		Row.BrakingDeceleration = Move->BrakingDecelerationWalking;
		Row.GroundFriction = Move->GroundFriction;
		Row.BrakingFrictionFactor = Move->BrakingFrictionFactor;
		Row.PawnLoc = Character->GetActorLocation();
		Row.CapsuleRadius = Character->GetCapsuleComponent()->GetScaledCapsuleRadius();
		Row.CapsuleHalfHeight = Character->GetCapsuleComponent()->GetScaledCapsuleHalfHeight();
		if (const UPrimitiveComponent* Base = Character->GetMovementBase())
		{
			Row.BaseName = GetNameSafe(Base->GetOwner());
			Row.BaseMobility = UEnum::GetValueAsString(Base->Mobility.GetValue());
		}
	}
	else if (const ACmcLabBaselinePawn* Baseline = Cast<ACmcLabBaselinePawn>(TrialPawn))
	{
		const FCmcBaselineRules& Rules = Baseline->GetRules();
		Row.PawnClass = Baseline->GetClass()->GetName();
		Row.MaxWalkSpeed = Rules.MaxWalkSpeed;
		Row.MaxAcceleration = Rules.MaxAcceleration;
		Row.BrakingDeceleration = Rules.BrakingDeceleration;
		Row.GroundFriction = Rules.GroundFriction;
		Row.BrakingFrictionFactor = Rules.BrakingFrictionFactor;
		Row.PawnLoc = Baseline->GetActorLocation();
		Row.CapsuleRadius = Baseline->GetCapsuleRadius();
		Row.CapsuleHalfHeight = Baseline->GetCapsuleHalfHeight();
		if (const UPrimitiveComponent* Base = Baseline->GetFloor())
		{
			Row.BaseName = GetNameSafe(Base->GetOwner());
			Row.BaseMobility = UEnum::GetValueAsString(Base->Mobility.GetValue());
		}
	}
	AddRow(RunInfoTable, Row);
}

void UCmcLabRunSubsystem::OnRecordCommand(const TArray<FString>& Args)
{
	const UCmcLabSettings& S = *GetDefault<UCmcLabSettings>();
	if (!S.RecordEnabled)
	{
		UE_LOG(LogCmcLab, Error, TEXT("cmclab.RecordInput needs -CmcLab.RecordEnabled=1"));
		return;
	}
	const bool bStart = Args.Num() >= 1 && Args[0] == TEXT("start");
	const bool bStop = Args.Num() >= 1 && Args[0] == TEXT("stop");
	if (Args.Num() >= 2)
	{
		RecordFileName = FPaths::GetCleanFilename(Args[1]);
	}
	if (bStart && !bInputRecording && !RecordFileName.IsEmpty())
	{
		RecordedInput.Reset();
		RecordedInput.Reserve(FMath::CeilToInt32(FrameRowsPerSecond * S.TrialSeconds));
		RecordStartWorldS = -1.0;
		bInputRecording = true;
		AddEvent(TEXT("record_start"));
	}
	else if (bStop)
	{
		StopInputRecording();
	}
	else
	{
		UE_LOG(LogCmcLab, Error, TEXT("usage: cmclab.RecordInput start <file> | stop [<file>]"));
	}
}

void UCmcLabRunSubsystem::AddRecordedInput(double WorldS, const FVector& Pending, float YawDeg)
{
	if (RecordStartWorldS < 0.0)
	{
		RecordStartWorldS = WorldS;
	}
	const FRotationMatrix Axes(FRotator(0.f, YawDeg, 0.f));
	FCmcInputSample Sample;
	Sample.TimeS = WorldS - RecordStartWorldS;
	Sample.MoveFwd = FMath::Clamp(static_cast<float>(Pending | Axes.GetUnitAxis(EAxis::X)), -1.f, 1.f);
	Sample.MoveRight = FMath::Clamp(static_cast<float>(Pending | Axes.GetUnitAxis(EAxis::Y)), -1.f, 1.f);
	Sample.YawDeg = YawDeg;
	RecordedInput.Add(Sample);
}

void UCmcLabRunSubsystem::StopInputRecording()
{
	if (!bInputRecording)
	{
		return;
	}
	bInputRecording = false;
	AddEvent(TEXT("record_stop"), RecordedInput.Num());
	const FString Dir = FPaths::Combine(FPaths::ProjectDir(), TEXT("Inputs"));
	const FString Name = FPaths::GetBaseFilename(RecordFileName);
	FString Path = FPaths::Combine(Dir, Name + TEXT(".csv"));
	if (IFileManager::Get().FileExists(*Path))
	{
		Path = FPaths::Combine(Dir, Name + FDateTime::Now().ToString(TEXT("_%Y%m%d_%H%M%S.csv")));
	}
	if (!RecordedInput.Save(Path, GetDefault<UCmcLabSettings>()->RunId))
	{
		Warnings.Add(TEXT("record_save_failed"));
		return;
	}
	UE_LOG(LogCmcLab, Log, TEXT("CmcLab recorded %d rows to %s"), RecordedInput.Num(), *Path);
}

void UCmcLabRunSubsystem::SetDeadline(double Seconds, const TCHAR* Reason, uint8 ExitCode)
{
	DeadlineQpc = FPlatformTime::Seconds() + Seconds;
	DeadlineReason = Reason;
	DeadlineExitCode = ExitCode;
}

bool UCmcLabRunSubsystem::TickWatchdog(float DeltaTime)
{
	if (!bExiting && DeadlineQpc > 0.0 && FPlatformTime::Seconds() > DeadlineQpc)
	{
		if (DeadlineExitCode == 0)
		{
			ExitClean();
		}
		else
		{
			FailAndExit(DeadlineExitCode, DeadlineReason);
		}
	}
	return true;
}

void UCmcLabRunSubsystem::OnNetworkFailure(UWorld* World, UNetDriver* Driver, ENetworkFailure::Type Type, const FString& Error)
{
	// 호스트의 연결 끊김은 GameMode::Logout이 처리한다.
	if (Role == ECmcRole::Host || bExiting)
	{
		return;
	}
	if (bFlushed)
	{
		ExitClean();
	}
	else
	{
		FailAndExit(CmcLabExit::PeerLost, TEXT("host_lost"));
	}
}

void UCmcLabRunSubsystem::OnTravelFailure(UWorld* World, ETravelFailure::Type Type, const FString& Error)
{
	if (!bExiting)
	{
		FailAndExit(CmcLabExit::PeerLost, TEXT("travel_failure"));
	}
}

bool UCmcLabRunSubsystem::Flush()
{
	if (bFlushed)
	{
		return bFlushOk;
	}
	AddEvent(TEXT("flush_begin"));
	bFlushed = true;	// 여기부터 AddRow는 아무것도 하지 않는다.

	bool bTablesOk = !OutputDir.IsEmpty();
	if (Role != ECmcRole::None)
	{
		for (const TUniquePtr<FCmcTableBase>& Table : Tables)
		{
			const FString Path = FPaths::Combine(OutputDir, FString::Printf(TEXT("%s_%s.csv"), RoleName(), *Table->Name));
			bTablesOk &= Table->SaveCsv(Path, RoleName());
		}
	}
	bFlushOk = WriteMeta(bTablesOk) && bTablesOk && Role != ECmcRole::None;
	if (bFlushOk)
	{
		bFlushOk = FFileHelper::SaveStringToFile(TEXT("ok\n"),
			*FPaths::Combine(OutputDir, FString::Printf(TEXT("%s_FLUSH_OK"), RoleName())));
	}
	return bFlushOk;
}

bool UCmcLabRunSubsystem::WriteMeta(bool bTablesOk) const
{
	if (OutputDir.IsEmpty())
	{
		return false;
	}
	TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
	Root->SetStringField(TEXT("role"), RoleName());
	Root->SetBoolField(TEXT("tables_ok"), bTablesOk);
	Root->SetStringField(TEXT("last_phase"), PhaseName());
	TSharedRef<FJsonObject> TableRows = MakeShared<FJsonObject>();
	TArray<TSharedPtr<FJsonValue>> WarningValues;
	for (const FString& Warning : Warnings)
	{
		WarningValues.Add(MakeShared<FJsonValueString>(Warning));
	}
	for (const TUniquePtr<FCmcTableBase>& Table : Tables)
	{
		TableRows->SetNumberField(Table->Name, Table->NumRows());
		if (Table->bGrew)
		{
			WarningValues.Add(MakeShared<FJsonValueString>(FString::Printf(TEXT("reserve_exceeded:%s"), *Table->Name)));
		}
	}
	Root->SetObjectField(TEXT("rows"), TableRows);
	Root->SetArrayField(TEXT("warnings"), WarningValues);

	FString Text;
	const TSharedRef<TJsonWriter<>> Writer = TJsonWriterFactory<>::Create(&Text);
	FJsonSerializer::Serialize(Root, Writer);
	const TCHAR* Prefix = Role == ECmcRole::None ? TEXT("unresolved") : RoleName();
	return FFileHelper::SaveStringToFile(Text, *FPaths::Combine(OutputDir, FString::Printf(TEXT("%s_meta.json"), Prefix)),
		FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM);
}

void UCmcLabRunSubsystem::ExitClean()
{
	bExiting = true;
	FPlatformMisc::RequestExit(/*Force=*/false, TEXT("CmcLab"));
}

void UCmcLabRunSubsystem::FailAndExit(uint8 ExitCode, const TCHAR* Reason)
{
	bExiting = true;
	Warnings.Add(FString::Printf(TEXT("fail:%s"), Reason));
	UE_LOG(LogCmcLab, Error, TEXT("CmcLab failed: %s (exit %d)"), Reason, ExitCode);
	// 맵 로드 전 실패는 저장할 표가 없다. 원래 코드를 유지한다.
	const bool bSaved = Flush();
	const uint8 Code = bSaved || Role == ECmcRole::None ? ExitCode : CmcLabExit::FlushFailed;
	GLog->Flush();
	FPlatformMisc::RequestExitWithStatus(/*Force=*/true, Code, TEXT("CmcLab"));	// 정상 종료 경로로는 0이 아닌 코드를 낼 수 없다.
}

const TCHAR* UCmcLabRunSubsystem::RoleName() const
{
	return Role == ECmcRole::Host ? TEXT("host") : Role == ECmcRole::Client ? TEXT("client") : TEXT("none");
}

const TCHAR* UCmcLabRunSubsystem::PhaseName() const
{
	switch (Phase)
	{
	case ECmcPhase::Warmup: return TEXT("warmup");
	case ECmcPhase::Trial: return TEXT("trial");
	case ECmcPhase::Post: return TEXT("post");
	default: return TEXT("wait");
	}
}
