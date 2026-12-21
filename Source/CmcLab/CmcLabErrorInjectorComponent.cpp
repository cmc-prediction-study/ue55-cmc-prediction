#include "CmcLabErrorInjectorComponent.h"
#include "CmcLabRunSubsystem.h"
#include "CmcLabSettings.h"
#include "Engine/World.h"
#include "GameFramework/Character.h"
#include "GameFramework/CharacterMovementComponent.h"

UCmcLabErrorInjectorComponent::UCmcLabErrorInjectorComponent()
{
	PrimaryComponentTick.bCanEverTick = true;
	PrimaryComponentTick.bStartWithTickEnabled = false;
	PrimaryComponentTick.TickGroup = TG_PrePhysics;
}

void UCmcLabErrorInjectorComponent::BeginTrial(UCmcLabRunSubsystem* InLab, double InTrialStartWorldS)
{
	const UCmcLabSettings& S = *GetDefault<UCmcLabSettings>();
	const ACharacter* Character = Cast<ACharacter>(GetOwner());
	if (S.InjectMode == ECmcInjectMode::None || !Character || Character->GetLocalRole() != ROLE_Authority
		|| Character->GetRemoteRole() != ROLE_AutonomousProxy || Character->IsLocallyControlled())
	{
		return;
	}
	Lab = InLab;
	Move = Character->GetCharacterMovement();
	TrialStartWorldS = InTrialStartWorldS;
	const float Base = Move->MaxWalkSpeed;
	const float Target = Base + S.InjectDeltaSpeed;
	if (S.InjectMode == ECmcInjectMode::Sustained)
	{
		ModeName = TEXT("Sustained");
		Steps.Add({S.InjectStartSeconds, Target, 0, TEXT("on")});
	}
	else
	{
		ModeName = TEXT("Pulse");
		for (int32 Index = 0; Index < S.InjectCount; ++Index)
		{
			const double On = S.InjectStartSeconds + static_cast<double>(Index) * S.InjectPeriodSeconds;
			Steps.Add({On, Target, Index + 1, TEXT("on")});
			Steps.Add({On + S.InjectDurationSeconds, Base, Index + 1, TEXT("off")});
		}
	}
	SetComponentTickEnabled(true);
}

void UCmcLabErrorInjectorComponent::TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction)
{
	Super::TickComponent(DeltaTime, TickType, ThisTickFunction);

	const double ElapsedS = GetWorld()->GetTimeSeconds() - TrialStartWorldS;
	while (NextStep < Steps.Num() && ElapsedS >= Steps[NextStep].AtS)
	{
		const FStep& Step = Steps[NextStep++];
		FCmcSrvInjectRow Row;
		Row.Mode = ModeName;
		Row.Action = Step.Action;
		Row.PulseIndex = Step.PulseIndex;
		Row.PrevSpeed = Move->MaxWalkSpeed;
		Row.NewSpeed = Step.Speed;
		Row.ScheduledS = Step.AtS;
		Row.ElapsedS = ElapsedS;
		Move->MaxWalkSpeed = Step.Speed;
		Lab->AddRow(Lab->GetInjectTable(), Row);
	}
	if (NextStep >= Steps.Num())
	{
		SetComponentTickEnabled(false);
	}
}
