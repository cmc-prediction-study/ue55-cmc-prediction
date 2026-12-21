#include "CmcLabBaselinePawn.h"
#include "CmcLab.h"
#include "CmcLabGameMode.h"
#include "CmcLabRunSubsystem.h"
#include "Camera/CameraComponent.h"
#include "Components/CapsuleComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/CollisionProfile.h"
#include "Engine/GameInstance.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "GameFramework/Character.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/SpringArmComponent.h"
#include "UObject/ConstructorHelpers.h"

namespace
{
	constexpr float MinTickTime = 1e-6f;			// CMC.cpp:90
	constexpr float BrakeToStopVelocity = 10.f;		// CMC.cpp:93
	constexpr float OverVelocityPercent = 1.01f;	// MovementComponent.cpp:412
	constexpr double FloorTraceCm = 1000.0;
	constexpr double BasicShapeSizeCm = 100.0;
}

ACmcLabBaselinePawn::ACmcLabBaselinePawn()
{
	PrimaryActorTick.bCanEverTick = true;
	// 소유 클라이언트로 오지 않는다(ActorReplication.cpp:557-558). 위치는 ClientUpdateState로만 받는다.
	SetReplicatingMovement(false);

	Capsule = CreateDefaultSubobject<UCapsuleComponent>(TEXT("Capsule"));
	Capsule->SetCollisionProfileName(UCollisionProfile::NoCollision_ProfileName);
	RootComponent = Capsule;

	Mesh = CreateDefaultSubobject<UStaticMeshComponent>(TEXT("Mesh"));
	Mesh->SetupAttachment(Capsule);
	Mesh->SetCollisionProfileName(UCollisionProfile::NoCollision_ProfileName);
	static ConstructorHelpers::FObjectFinder<UStaticMesh> Cylinder(TEXT("/Engine/BasicShapes/Cylinder.Cylinder"));
	if (Cylinder.Succeeded())
	{
		Mesh->SetStaticMesh(Cylinder.Object);
	}

	CameraBoom = CreateDefaultSubobject<USpringArmComponent>(TEXT("CameraBoom"));
	CameraBoom->SetupAttachment(Capsule);
	CameraBoom->TargetArmLength = 400.f;
	CameraBoom->bUsePawnControlRotation = true;
	FollowCamera = CreateDefaultSubobject<UCameraComponent>(TEXT("FollowCamera"));
	FollowCamera->SetupAttachment(CameraBoom, USpringArmComponent::SocketName);
}

void ACmcLabBaselinePawn::BeginPlay()
{
	Super::BeginPlay();

	Lab = GetGameInstance()->GetSubsystem<UCmcLabRunSubsystem>();
	if (!LoadRules())
	{
		UE_LOG(LogCmcLab, Error, TEXT("Baseline pawn cannot read the character class defaults"));
		if (Lab)
		{
			Lab->FailAndExit(CmcLabExit::BadConfig, TEXT("baseline_rules"));
		}
		return;
	}
	if (HasAuthority())
	{
		PlaceOnFloor();
	}
}

bool ACmcLabBaselinePawn::LoadRules()
{
	const UClass* CharacterClass = GetDefault<ACmcLabGameMode>()->DefaultPawnClass.Get();
	const ACharacter* Defaults = CharacterClass ? CharacterClass->GetDefaultObject<ACharacter>() : nullptr;
	if (!Defaults)
	{
		return false;
	}
	const UCharacterMovementComponent* Move = Defaults->GetCharacterMovement();
	Rules.MaxWalkSpeed = Move->MaxWalkSpeed;
	Rules.MaxAcceleration = Move->MaxAcceleration;
	Rules.MinAnalogWalkSpeed = Move->MinAnalogWalkSpeed;
	Rules.BrakingDeceleration = Move->BrakingDecelerationWalking;
	Rules.GroundFriction = Move->GroundFriction;
	Rules.BrakingFriction = Move->BrakingFriction;
	Rules.BrakingFrictionFactor = Move->BrakingFrictionFactor;
	Rules.BrakingSubStepTime = Move->BrakingSubStepTime;
	Rules.bUseSeparateBrakingFriction = Move->bUseSeparateBrakingFriction;

	const UCapsuleComponent* DefaultCapsule = Defaults->GetCapsuleComponent();
	const float Radius = DefaultCapsule->GetUnscaledCapsuleRadius();
	const float HalfHeight = DefaultCapsule->GetUnscaledCapsuleHalfHeight();
	Capsule->SetCapsuleSize(Radius, HalfHeight, /*bUpdateOverlaps=*/false);
	Mesh->SetRelativeScale3D(FVector(2.0 * Radius, 2.0 * Radius, 2.0 * HalfHeight) / BasicShapeSizeCm);
	return true;
}

float ACmcLabBaselinePawn::GetCapsuleRadius() const
{
	return Capsule->GetScaledCapsuleRadius();
}

float ACmcLabBaselinePawn::GetCapsuleHalfHeight() const
{
	return Capsule->GetScaledCapsuleHalfHeight();
}

void ACmcLabBaselinePawn::PlaceOnFloor()
{
	const FVector Start = GetActorLocation();
	FHitResult Hit;
	FCollisionQueryParams Params(SCENE_QUERY_STAT(CmcLabBaselineFloor), /*bTraceComplex=*/false, this);
	if (GetWorld()->LineTraceSingleByChannel(Hit, Start, Start - FVector(0.0, 0.0, FloorTraceCm), ECC_Visibility, Params))
	{
		Floor = Hit.GetComponent();
		SetActorLocation(FVector(Start.X, Start.Y, Hit.ImpactPoint.Z + GetCapsuleHalfHeight()));
	}
}

void ACmcLabBaselinePawn::Tick(float DeltaSeconds)
{
	Super::Tick(DeltaSeconds);

	if (HasAuthority())
	{
		TickServer(DeltaSeconds);
	}
	else if (IsLocallyControlled())
	{
		TickClient();
	}
}

void ACmcLabBaselinePawn::TickClient()
{
	// PC 틱 뒤에 돈다(Controller.cpp:491-512). 이번 프레임 재생 입력이 여기에 있다.
	const FVector Input = ConsumeMovementInputVector();
	const float YawDeg = GetControlRotation().Yaw;
	++NextSeq;
	if (Lab)
	{
		FCmcBaseCliSendRow Row;
		Row.Seq = NextSeq;
		Row.Input = Input;
		Row.YawDeg = YawDeg;
		Lab->AddRow(Lab->GetBaselineTables().CliSend, Row);
	}
	ServerSendInput(NextSeq, Input, YawDeg, FPlatformTime::Seconds());
}

void ACmcLabBaselinePawn::ServerSendInput_Implementation(int32 Seq, FVector Input, float YawDeg, double ClientQpcS)
{
	if (Seq <= LatestSeq)
	{
		++DroppedTotal;
		return;
	}
	LatestSeq = Seq;
	LatestInput = Input;
	LatestYawDeg = YawDeg;
	LatestClientQpcS = ClientQpcS;
	LatestRecvQpcS = FPlatformTime::Seconds();
	++ReceivedThisFrame;
}

void ACmcLabBaselinePawn::TickServer(float DeltaSeconds)
{
	if (!GetController())
	{
		return;	// 소유 연결이 없으면 Client RPC가 경고 로그만 남긴다.
	}
	StepVelocity(LatestInput, DeltaSeconds);
	const FVector NewLocation = GetActorLocation() + PawnVelocity * DeltaSeconds;
	SetActorLocation(NewLocation, /*bSweep=*/false, nullptr, ETeleportType::TeleportPhysics);
	if (Lab)
	{
		FCmcBaseSrvApplyRow Row;
		Row.Seq = LatestSeq;
		Row.ReceivedThisFrame = ReceivedThisFrame;
		Row.DroppedTotal = DroppedTotal;
		Row.ClientQpcS = LatestClientQpcS;
		Row.RecvQpcS = LatestRecvQpcS;
		Row.Input = LatestInput;
		Row.YawDeg = LatestYawDeg;
		Row.DtS = DeltaSeconds;
		Row.Loc = NewLocation;
		Row.Vel = PawnVelocity;
		Lab->AddRow(Lab->GetBaselineTables().SrvApply, Row);
	}
	ReceivedThisFrame = 0;
	ClientUpdateState(GetWorld()->GetTimeSeconds(), NewLocation, PawnVelocity, LatestSeq);
}

void ACmcLabBaselinePawn::ClientUpdateState_Implementation(double ServerWorldS, FVector Location, FVector InVelocity, int32 LastSeq)
{
	const bool bDropped = ServerWorldS <= LastServerWorldS;
	if (!bDropped)
	{
		LastServerWorldS = ServerWorldS;
		PawnVelocity = InVelocity;
		SetActorLocation(Location, /*bSweep=*/false, nullptr, ETeleportType::TeleportPhysics);
	}
	if (Lab)
	{
		FCmcBaseCliRecvRow Row;
		Row.ServerWorldS = ServerWorldS;
		Row.Loc = Location;
		Row.Vel = InVelocity;
		Row.LastSeq = LastSeq;
		Row.bDropped = bDropped;
		Lab->AddRow(Lab->GetBaselineTables().CliRecv, Row);
	}
}

void ACmcLabBaselinePawn::StepVelocity(const FVector& Input, float DeltaSeconds)
{
	if (DeltaSeconds < MinTickTime)
	{
		return;
	}
	// 입력 → 가속. CMC.cpp:7864-7880. Z는 평지라 버린다.
	const FVector Acceleration = FVector(Input.X, Input.Y, 0.0).GetClampedToMaxSize(1.0) * Rules.MaxAcceleration;
	const float Analog = Rules.MaxAcceleration > UE_SMALL_NUMBER && !Acceleration.IsZero()
		? FMath::Clamp(static_cast<float>(Acceleration.Size() / Rules.MaxAcceleration), 0.f, 1.f) : 0.f;	// CMC.cpp:7889-7898
	const float MaxInputSpeed = FMath::Max(Rules.MaxWalkSpeed * Analog, Rules.MinAnalogWalkSpeed);	// CMC.cpp:3759
	const auto IsOver = [this](float Limit)
	{
		return PawnVelocity.SizeSquared() > FMath::Square(FMath::Max(0.f, Limit)) * OverVelocityPercent;	// MovementComponent.cpp:406-414
	};
	const bool bZeroAcceleration = Acceleration.IsZero();
	const bool bOverMax = IsOver(MaxInputSpeed);

	if (bZeroAcceleration || bOverMax)	// CMC.cpp:3767-3779
	{
		const FVector OldVelocity = PawnVelocity;
		ApplyBraking(DeltaSeconds, Rules.bUseSeparateBrakingFriction ? Rules.BrakingFriction : Rules.GroundFriction);
		if (bOverMax && PawnVelocity.SizeSquared() < FMath::Square(MaxInputSpeed) && FVector::DotProduct(Acceleration, OldVelocity) > 0.0)
		{
			PawnVelocity = OldVelocity.GetSafeNormal() * MaxInputSpeed;
		}
	}
	else	// CMC.cpp:3780-3786
	{
		const FVector Direction = Acceleration.GetSafeNormal();
		PawnVelocity -= (PawnVelocity - Direction * PawnVelocity.Size()) * FMath::Min(DeltaSeconds * Rules.GroundFriction, 1.f);
	}
	if (!bZeroAcceleration)	// CMC.cpp:3795-3800
	{
		const double Limit = IsOver(MaxInputSpeed) ? PawnVelocity.Size() : MaxInputSpeed;
		PawnVelocity = (PawnVelocity + Acceleration * DeltaSeconds).GetClampedToMaxSize(Limit);
	}
}

void ACmcLabBaselinePawn::ApplyBraking(float DeltaSeconds, float Friction)
{
	if (PawnVelocity.IsZero())
	{
		return;
	}
	const float ScaledFriction = FMath::Max(0.f, Friction * FMath::Max(0.f, Rules.BrakingFrictionFactor));
	const float Braking = FMath::Max(0.f, Rules.BrakingDeceleration);
	if (ScaledFriction == 0.f && Braking == 0.f)
	{
		return;
	}
	const FVector OldVelocity = PawnVelocity;
	const FVector RevAccel = Braking == 0.f ? FVector::ZeroVector : -Braking * PawnVelocity.GetSafeNormal();
	const float MaxTimeStep = FMath::Clamp(Rules.BrakingSubStepTime, 1.f / 75.f, 1.f / 20.f);
	float Remaining = DeltaSeconds;
	while (Remaining >= MinTickTime)
	{
		const float Dt = Remaining > MaxTimeStep && ScaledFriction != 0.f ? FMath::Min(MaxTimeStep, Remaining * 0.5f) : Remaining;
		Remaining -= Dt;
		PawnVelocity += (-ScaledFriction * PawnVelocity + RevAccel) * Dt;
		if ((PawnVelocity | OldVelocity) <= 0.0)
		{
			PawnVelocity = FVector::ZeroVector;
			return;
		}
	}
	const double SizeSquared = PawnVelocity.SizeSquared();
	if (SizeSquared <= UE_KINDA_SMALL_NUMBER || (Braking != 0.f && SizeSquared <= FMath::Square(BrakeToStopVelocity)))
	{
		PawnVelocity = FVector::ZeroVector;
	}
}
