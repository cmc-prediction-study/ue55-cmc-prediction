#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Pawn.h"
#include "CmcLabBaselinePawn.generated.h"

class UCameraComponent;
class UCapsuleComponent;
class UCmcLabRunSubsystem;
class UPrimitiveComponent;
class USpringArmComponent;
class UStaticMeshComponent;

/** 캐릭터 클래스 CDO의 CMC 값. 기준 폰 회차에는 캐릭터 인스턴스가 없다. 같은 값인지는 run_info로 대조한다. */
struct FCmcBaselineRules
{
	float MaxWalkSpeed = 0.f;
	float MaxAcceleration = 0.f;
	float MinAnalogWalkSpeed = 0.f;
	float BrakingDeceleration = 0.f;
	float GroundFriction = 0.f;
	float BrakingFriction = 0.f;
	float BrakingFrictionFactor = 0.f;
	float BrakingSubStepTime = 0.f;
	bool bUseSeparateBrakingFriction = false;
};

/** CMC 없는 기준 폰(블록 E). 클라이언트는 입력만 보내고 서버 결과를 그대로 보여 준다. 예측도 스무딩도 없다. 평지 걷기만 다룬다. */
UCLASS()
class ACmcLabBaselinePawn : public APawn
{
	GENERATED_BODY()

public:
	ACmcLabBaselinePawn();

	virtual void Tick(float DeltaSeconds) override;
	virtual FVector GetVelocity() const override { return PawnVelocity; }

	const FCmcBaselineRules& GetRules() const { return Rules; }
	float GetCapsuleRadius() const;
	float GetCapsuleHalfHeight() const;
	/** 서버에서만 있다. 시작 검사에 쓴다. */
	const UPrimitiveComponent* GetFloor() const { return Floor; }

	UFUNCTION(Server, Unreliable)
	void ServerSendInput(int32 Seq, FVector Input, float YawDeg, double ClientQpcS);

	UFUNCTION(Client, Unreliable)
	void ClientUpdateState(double ServerWorldS, FVector Location, FVector InVelocity, int32 LastSeq);

protected:
	virtual void BeginPlay() override;

private:
	bool LoadRules();
	void PlaceOnFloor();
	void TickClient();
	void TickServer(float DeltaSeconds);
	/** CMC.cpp:3720-3814의 평지 걷기 분기. 요청 이동, 강제 최대 가속, 유체 마찰, 회피는 쓰지 않아 뺐다. */
	void StepVelocity(const FVector& Input, float DeltaSeconds);
	/** CMC.cpp:4234-4284. */
	void ApplyBraking(float DeltaSeconds, float Friction);

	UPROPERTY(VisibleAnywhere)
	TObjectPtr<UCapsuleComponent> Capsule;

	UPROPERTY(VisibleAnywhere)
	TObjectPtr<UStaticMeshComponent> Mesh;

	UPROPERTY(VisibleAnywhere)
	TObjectPtr<USpringArmComponent> CameraBoom;

	UPROPERTY(VisibleAnywhere)
	TObjectPtr<UCameraComponent> FollowCamera;

	UPROPERTY(Transient)
	TObjectPtr<UCmcLabRunSubsystem> Lab;

	UPROPERTY(Transient)
	TObjectPtr<UPrimitiveComponent> Floor;

	FCmcBaselineRules Rules;
	FVector PawnVelocity = FVector::ZeroVector;

	// 클라이언트
	int32 NextSeq = 0;
	double LastServerWorldS = -1.0;

	// 서버
	FVector LatestInput = FVector::ZeroVector;
	float LatestYawDeg = 0.f;
	int32 LatestSeq = 0;
	double LatestClientQpcS = 0.0;
	double LatestRecvQpcS = 0.0;
	int32 ReceivedThisFrame = 0;
	int32 DroppedTotal = 0;
};
