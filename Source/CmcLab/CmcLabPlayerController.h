#pragma once

#include "CoreMinimal.h"
#include "GameFramework/PlayerController.h"
#include "CmcLabPlayerController.generated.h"

class UCmcLabRunSubsystem;

UCLASS()
class ACmcLabPlayerController : public APlayerController
{
	GENERATED_BODY()

public:
	UFUNCTION(Client, Reliable)
	void ClientStartTrial(double ServerStartWorldS);

	UFUNCTION(Client, Reliable)
	void ClientEndTrial(double ServerEndWorldS);

	/** 호스트가 보고를 받고 저장까지 끝냈다는 응답. 지연 큐에 남은 보고가 사라지지 않도록 이걸 받고 끝낸다. */
	UFUNCTION(Client, Reliable)
	void ClientAckFlushed();

	UFUNCTION(Server, Reliable)
	void ServerReportFlushed(double ClientSendQpcS);

	virtual void PlayerTick(float DeltaTime) override;
	virtual void PostProcessInput(const float DeltaTime, const bool bGamePaused) override;

protected:
	/** 호스트와 클라이언트 모두 스펙테이터 폰을 쓰지 않는다. */
	virtual ASpectatorPawn* SpawnSpectatorPawn() override { return nullptr; }

	/** 입력 재생. CMC 틱보다 먼저 돌아야 하므로 PlayerTick의 Super 앞에서 부른다(P0 7번). */
	void ApplyReplayInput(float DeltaTime);

	/** 검증 전용 입력(UCmcLabSettings::TestInputPeriodSeconds). 재생과 동시에 켜면 코드 12다. */
	void ApplyTestInput(float DeltaTime);

private:
	UCmcLabRunSubsystem* GetLab() const;
	bool bTrialRunning = false;
	float TestInputElapsedS = 0.f;
	double ReplayStartWorldS = -1.0;	// 재생 첫 프레임의 월드 시각. 그 프레임이 t = 0이다.
	int32 ReplayCursor = 0;
	bool bReplayApplied = false;
	FVector ReplayExpected = FVector::ZeroVector;
};
