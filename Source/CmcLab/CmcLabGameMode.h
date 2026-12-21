// Copyright Epic Games, Inc. All Rights Reserved.

#pragma once

#include "CoreMinimal.h"
#include "GameFramework/GameModeBase.h"
#include "CmcLabGameMode.generated.h"

class UPrimitiveComponent;
class ACmcLabPlayerController;
class UCmcLabRunSubsystem;

UCLASS(minimalapi)
class ACmcLabGameMode : public AGameModeBase
{
	GENERATED_BODY()

public:
	ACmcLabGameMode();

	virtual bool MustSpectate_Implementation(APlayerController* NewPlayerController) const override;
	virtual AActor* ChoosePlayerStart_Implementation(AController* Player) override;
	virtual UClass* GetDefaultPawnClassForController_Implementation(AController* InController) override;
	virtual void Logout(AController* Exiting) override;

	void OnClientFlushed(ACmcLabPlayerController* Client, double ClientSendQpcS);

protected:
	virtual void FinishRestartPlayer(AController* NewPlayer, const FRotator& StartRotation) override;

private:
	UCmcLabRunSubsystem* GetLab() const;
	/** 주입 뒤 속도가 양수이고, FloorCheckSeconds 동안 바닥 끝에 닿지 않는지 본다. */
	bool CheckInjectAndFloor(const APawn& Pawn, float BaseSpeed, const UPrimitiveComponent* Floor, FString& OutError) const;
	void TryStartTrial();
	void EndTrial();

	UPROPERTY()
	TObjectPtr<ACmcLabPlayerController> TrialClient;

	FTimerHandle TrialTimer;
	bool bClientFlushed = false;
};
