#pragma once

#include "CoreMinimal.h"
#include "Components/ActorComponent.h"
#include "CmcLabErrorInjectorComponent.generated.h"

class UCharacterMovementComponent;
class UCmcLabRunSubsystem;

/** 서버에서만 MaxWalkSpeed를 정해 둔 시각에 바꾼다. 틱은 BeginTrial에서만 켠다. */
UCLASS()
class UCmcLabErrorInjectorComponent : public UActorComponent
{
	GENERATED_BODY()

public:
	UCmcLabErrorInjectorComponent();

	/** 호스트의 TryStartTrial이 부른다. 모드가 None이거나 원격 자율 프록시가 아니면 아무것도 하지 않는다. */
	void BeginTrial(UCmcLabRunSubsystem* InLab, double InTrialStartWorldS);

	virtual void TickComponent(float DeltaTime, enum ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction) override;

private:
	struct FStep
	{
		double AtS = 0.0;
		float Speed = 0.f;
		int32 PulseIndex = 0;
		const TCHAR* Action = TEXT("");
	};

	TArray<FStep> Steps;
	int32 NextStep = 0;
	double TrialStartWorldS = 0.0;
	const TCHAR* ModeName = TEXT("");

	UPROPERTY(Transient)
	TObjectPtr<UCharacterMovementComponent> Move;

	UPROPERTY(Transient)
	TObjectPtr<UCmcLabRunSubsystem> Lab;
};
