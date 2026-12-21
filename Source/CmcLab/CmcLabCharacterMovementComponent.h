#pragma once

#include "CoreMinimal.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "CmcLabCharacterMovementComponent.generated.h"

class UCmcLabRunSubsystem;

/** 합쳐진 이동 수를 남기는 저장 이동. 계측이 켜졌을 때만 쓴다. */
class FSavedMove_CmcLab : public FSavedMove_Character
{
public:
	virtual void Clear() override;
	virtual void CombineWith(const FSavedMove_Character* OldMove, ACharacter* InCharacter, APlayerController* PC, const FVector& OldStartLocation) override;

	int32 MergedMoves = 1;
};

class FNetworkPredictionData_Client_CmcLab : public FNetworkPredictionData_Client_Character
{
public:
	explicit FNetworkPredictionData_Client_CmcLab(const UCharacterMovementComponent& ClientMovement)
		: FNetworkPredictionData_Client_Character(ClientMovement) {}

	virtual FSavedMovePtr AllocateNewMove() override;
};

/**
 * 03 파일 6절의 기록을 만드는 CMC. 모든 오버라이드는 Super를 부르고 그 앞뒤에서 값을 읽기만 한다.
 * 판정 구분 규칙과 줄 근거는 docs/plans/S3_instrumented_cmc.md 5.3절이다.
 */
UCLASS()
class UCmcLabCharacterMovementComponent : public UCharacterMovementComponent
{
	GENERATED_BODY()

public:
	virtual void BeginPlay() override;
	virtual FNetworkPredictionData_Client* GetPredictionData_Client() const override;

	virtual void ServerMove_PerformMovement(const FCharacterNetworkMoveData& MoveData) override;
	virtual void SendClientAdjustment() override;
	virtual bool ForcePositionUpdate(float DeltaTime) override;

	virtual void ClientHandleMoveResponse(const FCharacterMoveResponseDataContainer& MoveResponse) override;
	virtual void ClientAdjustPosition_Implementation(float TimeStamp, FVector NewLoc, FVector NewVel, UPrimitiveComponent* NewBase, FName NewBaseBoneName, bool bHasBase, bool bBaseRelativePosition, uint8 ServerMovementMode, TOptional<FRotator> OptionalRotation = TOptional<FRotator>()) override;

protected:
	virtual void ServerMoveHandleClientError(float ClientTimeStamp, float DeltaTime, const FVector& Accel, const FVector& RelativeClientLocation, UPrimitiveComponent* ClientMovementBase, FName ClientBaseBoneName, uint8 ClientMovementMode) override;
	virtual bool ServerCheckClientError(float ClientTimeStamp, float DeltaTime, const FVector& Accel, const FVector& ClientWorldLocation, const FVector& RelativeClientLocation, UPrimitiveComponent* ClientMovementBase, FName ClientBaseBoneName, uint8 ClientMovementMode) override;
	virtual bool ServerExceedsAllowablePositionError(float ClientTimeStamp, float DeltaTime, const FVector& Accel, const FVector& ClientWorldLocation, const FVector& RelativeClientLocation, UPrimitiveComponent* ClientMovementBase, FName ClientBaseBoneName, uint8 ClientMovementMode) override;
	virtual bool ServerShouldUseAuthoritativePosition(float ClientTimeStamp, float DeltaTime, const FVector& Accel, const FVector& ClientWorldLocation, const FVector& RelativeClientLocation, UPrimitiveComponent* ClientMovementBase, FName ClientBaseBoneName, uint8 ClientMovementMode) override;

	virtual void CallServerMovePacked(const FSavedMove_Character* NewMove, const FSavedMove_Character* PendingMove, const FSavedMove_Character* OldMove) override;
	virtual bool ClientUpdatePositionAfterServerUpdate() override;

private:
	bool IsServerTarget() const;
	bool IsClientTarget() const;
	FVector ClientLocToWorld(const FVector& Reported, const UPrimitiveComponent* Base, FName BaseBone) const;
	void RecordSentMove(int32 Seq, const TCHAR* MoveType, const FSavedMove_Character* Move, const FSavedMovePtr& LastAcked);

	/** 계측이 꺼졌거나 서브시스템이 없으면(PIE) nullptr이고 모든 훅이 Super만 부른다. */
	UPROPERTY(Transient)
	TObjectPtr<UCmcLabRunSubsystem> Lab;

	/** ServerMoveHandleClientError 한 번 안에서 엔진 함수가 돌려준 값. */
	struct FJudgeProbe
	{
		bool bExceeds = false;
		bool bCheck = false;
		bool bAuthoritative = false;
	};
	FJudgeProbe Probe;

	// 칸에 마지막으로 적힌 판정. 덮어쓴 판정의 종류와 프레임을 남기려고 둔다.
	uint64 SlotFrame = 0;
	const TCHAR* SlotKind = TEXT("");

	int32 RpcSeq = 0;

	// 재실행 한 번에 묶이는 보정. 재실행 전에 보정이 또 오면 같은 묶음이다.
	int32 BatchSeq = 0;
	int32 BatchCorrections = 0;
	float BatchTargetTs = -1.f;
};
