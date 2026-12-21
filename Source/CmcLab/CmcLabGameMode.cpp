// Copyright Epic Games, Inc. All Rights Reserved.

#include "CmcLabGameMode.h"
#include "CmcLab.h"
#include "CmcLabBaselinePawn.h"
#include "CmcLabCharacter.h"
#include "CmcLabErrorInjectorComponent.h"
#include "CmcLabPlayerController.h"
#include "CmcLabRunSubsystem.h"
#include "CmcLabSettings.h"
#include "Components/PrimitiveComponent.h"
#include "Engine/Engine.h"
#include "Engine/GameInstance.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/PlayerStart.h"
#include "TimerManager.h"
#include "UObject/ConstructorHelpers.h"

ACmcLabGameMode::ACmcLabGameMode()
{
	// set default pawn class to our Blueprinted character
	static ConstructorHelpers::FClassFinder<APawn> PlayerPawnBPClass(TEXT("/Game/ThirdPerson/Blueprints/BP_ThirdPersonCharacter"));
	if (PlayerPawnBPClass.Class != NULL)
	{
		DefaultPawnClass = PlayerPawnBPClass.Class;
	}
	PlayerControllerClass = ACmcLabPlayerController::StaticClass();
}

UCmcLabRunSubsystem* ACmcLabGameMode::GetLab() const
{
	return GetGameInstance()->GetSubsystem<UCmcLabRunSubsystem>();
}

bool ACmcLabGameMode::MustSpectate_Implementation(APlayerController* NewPlayerController) const
{
	// 서브시스템이 없는 PIE에서는 템플릿 동작을 유지한다.
	if (GetLab() && NewPlayerController && NewPlayerController->IsLocalPlayerController())
	{
		return true;
	}
	return Super::MustSpectate_Implementation(NewPlayerController);
}

AActor* ACmcLabGameMode::ChoosePlayerStart_Implementation(AController* Player)
{
	UCmcLabRunSubsystem* Lab = GetLab();
	if (!Lab)
	{
		return Super::ChoosePlayerStart_Implementation(Player);	// PIE는 템플릿 동작을 유지한다.
	}
	const UCmcLabSettings& S = *GetDefault<UCmcLabSettings>();
	const FVector2D Want(S.StartSpotX, S.StartSpotY);
	APlayerStart* Best = nullptr;
	double BestSq = TNumericLimits<double>::Max();
	for (TActorIterator<APlayerStart> It(GetWorld()); It; ++It)
	{
		const double DistSq = FVector2D::DistSquared(FVector2D(It->GetActorLocation()), Want);
		if (DistSq < BestSq)
		{
			BestSq = DistSq;
			Best = *It;
		}
	}
	if (!Best || BestSq > FMath::Square(S.StartSpotToleranceCm))
	{
		UE_LOG(LogCmcLab, Error, TEXT("No PlayerStart within %.1f cm of (%.1f, %.1f)"), S.StartSpotToleranceCm, S.StartSpotX, S.StartSpotY);
		Lab->FailAndExit(CmcLabExit::BadConfig, TEXT("start_spot"));
		return nullptr;
	}
	return Best;
}

UClass* ACmcLabGameMode::GetDefaultPawnClassForController_Implementation(AController* InController)
{
	if (GetLab() && GetDefault<UCmcLabSettings>()->PawnType == ECmcPawnType::Baseline)
	{
		return ACmcLabBaselinePawn::StaticClass();
	}
	return Super::GetDefaultPawnClassForController_Implementation(InController);
}

bool ACmcLabGameMode::CheckInjectAndFloor(const APawn& Pawn, float BaseSpeed, const UPrimitiveComponent* Floor, FString& OutError) const
{
	const UCmcLabSettings& S = *GetDefault<UCmcLabSettings>();
	const float Injected = S.InjectMode == ECmcInjectMode::None ? BaseSpeed : BaseSpeed + S.InjectDeltaSpeed;
	if (Injected <= 0.f || !Floor)
	{
		OutError = FString::Printf(TEXT("injected speed %.1f or floor %s is not usable"), Injected, *GetNameSafe(Floor));
		return false;
	}
	const FBox Box = Floor->Bounds.GetBox();
	const FVector Loc = Pawn.GetActorLocation();
	const double MarginCm = FMath::Min(FMath::Min(Loc.X - Box.Min.X, Box.Max.X - Loc.X), FMath::Min(Loc.Y - Box.Min.Y, Box.Max.Y - Loc.Y));
	const double Seconds = FMath::Max(S.TrialSeconds, S.FloorCheckSeconds);
	const double NeedCm = FMath::Max(BaseSpeed, Injected) * Seconds;
	if (NeedCm >= MarginCm)
	{
		OutError = FString::Printf(TEXT("%.0f cm in %.0f s exceeds the %.0f cm floor margin"), NeedCm, Seconds, MarginCm);
		return false;
	}
	return true;
}

void ACmcLabGameMode::FinishRestartPlayer(AController* NewPlayer, const FRotator& StartRotation)
{
	Super::FinishRestartPlayer(NewPlayer, StartRotation);

	UCmcLabRunSubsystem* Lab = GetLab();
	ACmcLabPlayerController* Client = Cast<ACmcLabPlayerController>(NewPlayer);
	if (!Lab || !Client || Client->IsLocalPlayerController() || !Client->GetPawn() || TrialClient)
	{
		return;
	}
	TrialClient = Client;

	const UCmcLabSettings& Settings = *GetDefault<UCmcLabSettings>();
	if (Settings.AdjustmentIntervalOverride >= 0.f)
	{
		if (UCharacterMovementComponent* Move = Client->GetPawn()->FindComponentByClass<UCharacterMovementComponent>())
		{
			Move->NetworkMinTimeBetweenClientAdjustments = Settings.AdjustmentIntervalOverride;
		}
	}
	if (APlayerController* HostPC = GEngine->GetFirstLocalPlayerController(GetWorld()))
	{
		HostPC->SetViewTarget(Client->GetPawn());
	}
	Lab->AddEvent(TEXT("possessed"));
	Lab->MarkWarmup();
	GetWorldTimerManager().SetTimer(TrialTimer, this, &ThisClass::TryStartTrial, Settings.WarmupSeconds, false);
}

void ACmcLabGameMode::TryStartTrial()
{
	UCmcLabRunSubsystem* Lab = GetLab();
	if (!Lab || !TrialClient || TrialClient->AcknowledgedPawn != TrialClient->GetPawn())
	{
		// 소유 확인이 아직 안 왔다. 시작 마감이 상한이다.
		GetWorldTimerManager().SetTimer(TrialTimer, this, &ThisClass::TryStartTrial, 0.1f, false);
		return;
	}
	APawn* Pawn = TrialClient->GetPawn();
	const ACharacter* Character = Cast<ACharacter>(Pawn);
	const ACmcLabBaselinePawn* Baseline = Cast<ACmcLabBaselinePawn>(Pawn);
	UCmcLabErrorInjectorComponent* Injector = Character ? Character->FindComponentByClass<UCmcLabErrorInjectorComponent>() : nullptr;
	const float BaseSpeed = Character ? Character->GetCharacterMovement()->MaxWalkSpeed : Baseline ? Baseline->GetRules().MaxWalkSpeed : 0.f;
	const UPrimitiveComponent* Floor = Character ? Character->GetMovementBase() : Baseline ? Baseline->GetFloor() : nullptr;
	FString Error;
	if (!(Injector || Baseline) || !CheckInjectAndFloor(*Pawn, BaseSpeed, Floor, Error))
	{
		UE_LOG(LogCmcLab, Error, TEXT("Inject check failed: %s"), *Error);
		Lab->FailAndExit(CmcLabExit::BadConfig, TEXT("inject_check"));
		return;
	}
	const double WorldS = GetWorld()->GetTimeSeconds();
	Lab->CaptureRunInfo(Pawn);
	Lab->MarkTrialStart(TEXT("trial_start_send"), WorldS);
	TrialClient->ClientStartTrial(WorldS);
	if (Injector)
	{
		Injector->BeginTrial(Lab, WorldS);
	}
	GetWorldTimerManager().SetTimer(TrialTimer, this, &ThisClass::EndTrial, GetDefault<UCmcLabSettings>()->TrialSeconds, false);
}

void ACmcLabGameMode::EndTrial()
{
	UCmcLabRunSubsystem* Lab = GetLab();
	const double WorldS = GetWorld()->GetTimeSeconds();
	Lab->MarkTrialEnd(TEXT("trial_end_send"), WorldS);
	Lab->SetDeadline(GetDefault<UCmcLabSettings>()->FlushTimeoutSeconds, TEXT("flush_timeout"), CmcLabExit::PeerLost);
	TrialClient->ClientEndTrial(WorldS);
}

void ACmcLabGameMode::OnClientFlushed(ACmcLabPlayerController* Client, double ClientSendQpcS)
{
	UCmcLabRunSubsystem* Lab = GetLab();
	if (Client != TrialClient || !Lab)
	{
		return;
	}
	bClientFlushed = true;
	Lab->AddEvent(TEXT("flush_report_recv"), ClientSendQpcS);
	if (!Lab->Flush())
	{
		Lab->FailAndExit(CmcLabExit::FlushFailed, TEXT("flush_failed"));
		return;
	}
	Client->ClientAckFlushed();
	Lab->SetDeadline(GetDefault<UCmcLabSettings>()->ExitLingerSeconds, TEXT("exit_linger"), 0);
}

void ACmcLabGameMode::Logout(AController* Exiting)
{
	Super::Logout(Exiting);

	UCmcLabRunSubsystem* Lab = GetLab();
	if (!Lab || Exiting != TrialClient)
	{
		return;
	}
	if (bClientFlushed)
	{
		Lab->ExitClean();
	}
	else
	{
		Lab->FailAndExit(CmcLabExit::PeerLost, TEXT("client_lost"));
	}
}
