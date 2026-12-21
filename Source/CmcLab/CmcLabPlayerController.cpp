#include "CmcLabPlayerController.h"
#include "CmcLabGameMode.h"
#include "CmcLabRunSubsystem.h"
#include "CmcLabSettings.h"
#include "Engine/GameInstance.h"
#include "Engine/World.h"
#include "GameFramework/Character.h"
#include "GameFramework/CharacterMovementComponent.h"

UCmcLabRunSubsystem* ACmcLabPlayerController::GetLab() const
{
	return GetGameInstance()->GetSubsystem<UCmcLabRunSubsystem>();
}

void ACmcLabPlayerController::PlayerTick(float DeltaTime)
{
	if (bTrialRunning)
	{
		ApplyReplayInput(DeltaTime);
		ApplyTestInput(DeltaTime);	// 재생과 동시에 켜지면 ValidateLabSettings가 코드 12로 끝낸다.
	}
	Super::PlayerTick(DeltaTime);
}

void ACmcLabPlayerController::ApplyReplayInput(float DeltaTime)
{
	UCmcLabRunSubsystem* Lab = GetLab();
	APawn* Controlled = GetPawn();
	bReplayApplied = false;
	if (!Lab || !Controlled || Lab->GetInputSequence().IsEmpty())
	{
		return;
	}
	const FCmcInputSequence& Sequence = Lab->GetInputSequence();
	if (ReplayStartWorldS < 0.0)
	{
		ReplayStartWorldS = GetWorld()->GetTimeSeconds();
	}
	// 반 프레임을 더해 가장 가까운 프레임에 행을 맞춘다. 프레임마다 한 행인 녹화 파일이 프레임 시각의 흔들림에 튀지 않는다.
	const double SampleS = GetWorld()->GetTimeSeconds() - ReplayStartWorldS + 0.5 * DeltaTime;
	ReplayCursor = Sequence.Advance(ReplayCursor, SampleS);
	const FCmcInputSample& Sample = Sequence[ReplayCursor];
	const FRotator Yaw(0.f, Sample.YawDeg, 0.f);
	const FRotationMatrix Axes(Yaw);
	const FVector Forward = Axes.GetUnitAxis(EAxis::X);
	const FVector Right = Axes.GetUnitAxis(EAxis::Y);
	SetControlRotation(Yaw);
	Controlled->AddMovementInput(Forward, Sample.MoveFwd);
	Controlled->AddMovementInput(Right, Sample.MoveRight);
	ReplayExpected = Forward * Sample.MoveFwd + Right * Sample.MoveRight;
	bReplayApplied = true;
}

void ACmcLabPlayerController::PostProcessInput(const float DeltaTime, const bool bGamePaused)
{
	Super::PostProcessInput(DeltaTime, bGamePaused);

	UCmcLabRunSubsystem* Lab = bTrialRunning ? GetLab() : nullptr;
	const APawn* Controlled = GetPawn();
	if (!Lab || !Controlled)
	{
		return;
	}
	const FVector Pending = Controlled->GetPendingMovementInputVector();
	if (bReplayApplied)
	{
		const FCmcInputSample& Sample = Lab->GetInputSequence()[ReplayCursor];
		FCmcCliInputRow Row;
		Row.TS = GetWorld()->GetTimeSeconds() - ReplayStartWorldS;
		Row.RowIndex = ReplayCursor;
		Row.MoveFwd = Sample.MoveFwd;
		Row.MoveRight = Sample.MoveRight;
		Row.YawDeg = Sample.YawDeg;
		Row.Pending = Pending;
		Row.bInputLeak = !Pending.Equals(ReplayExpected, 1e-3);
		const ACharacter* ControlledCharacter = Cast<ACharacter>(Controlled);
		Row.ClientMaxWalkSpeed = ControlledCharacter ? ControlledCharacter->GetCharacterMovement()->MaxWalkSpeed : -1.f;
		Lab->AddRow(Lab->GetInputTable(), Row);
	}
	if (Lab->IsInputRecording())
	{
		// Move()가 같은 제어 회전으로 입력을 만들었다. UpdateRotation은 이 뒤에 돈다.
		Lab->AddRecordedInput(GetWorld()->GetTimeSeconds(), Pending, GetControlRotation().Yaw);
	}
}

void ACmcLabPlayerController::ApplyTestInput(float DeltaTime)
{
	const float Period = GetDefault<UCmcLabSettings>()->TestInputPeriodSeconds;
	APawn* Controlled = GetPawn();
	if (Period <= 0.f || !Controlled)
	{
		return;
	}
	TestInputElapsedS += DeltaTime;
	const bool bForward = FMath::FloorToInt32(TestInputElapsedS / Period) % 2 == 0;
	Controlled->AddMovementInput(FVector::ForwardVector, bForward ? 1.f : -1.f);
}

void ACmcLabPlayerController::ClientStartTrial_Implementation(double ServerStartWorldS)
{
	if (UCmcLabRunSubsystem* Lab = GetLab())
	{
		Lab->CaptureRunInfo(GetPawn());
		Lab->MarkTrialStart(TEXT("trial_start_recv"), ServerStartWorldS);
	}
	ReplayStartWorldS = -1.0;
	ReplayCursor = 0;
	bTrialRunning = true;
}

void ACmcLabPlayerController::ClientEndTrial_Implementation(double ServerEndWorldS)
{
	bTrialRunning = false;
	UCmcLabRunSubsystem* Lab = GetLab();
	if (!Lab)
	{
		return;
	}
	Lab->MarkTrialEnd(TEXT("trial_end_recv"), ServerEndWorldS);
	Lab->StopInputRecording();	// stop을 안 눌렀을 때. RecordEnabled 회차에서만 켜져 있다.
	if (!Lab->Flush())
	{
		Lab->FailAndExit(CmcLabExit::FlushFailed, TEXT("flush_failed"));
		return;
	}
	ServerReportFlushed(FPlatformTime::Seconds());
	// 저장은 끝났다. 응답이 안 오더라도 코드 0으로 끝낸다.
	Lab->SetDeadline(GetDefault<UCmcLabSettings>()->FlushTimeoutSeconds, TEXT("ack_timeout"), 0);
}

void ACmcLabPlayerController::ClientAckFlushed_Implementation()
{
	if (UCmcLabRunSubsystem* Lab = GetLab())
	{
		Lab->ExitClean();
	}
}

void ACmcLabPlayerController::ServerReportFlushed_Implementation(double ClientSendQpcS)
{
	if (ACmcLabGameMode* GameMode = GetWorld()->GetAuthGameMode<ACmcLabGameMode>())
	{
		GameMode->OnClientFlushed(this, ClientSendQpcS);
	}
}
