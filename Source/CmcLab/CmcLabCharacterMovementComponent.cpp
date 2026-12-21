#include "CmcLabCharacterMovementComponent.h"
#include "CmcLabRunSubsystem.h"
#include "CmcLabSettings.h"
#include "Engine/GameInstance.h"
#include "Engine/ReplicatedState.h"
#include "Engine/World.h"
#include "GameFramework/Character.h"
#include "GameFramework/GameNetworkManager.h"

namespace
{
	const TCHAR* MoveTypeName(FCharacterNetworkMoveData::ENetworkMoveType Type)
	{
		switch (Type)
		{
		case FCharacterNetworkMoveData::ENetworkMoveType::PendingMove: return TEXT("Pending");
		case FCharacterNetworkMoveData::ENetworkMoveType::OldMove: return TEXT("Old");
		default: return TEXT("New");
		}
	}
}

void FSavedMove_CmcLab::Clear()
{
	FSavedMove_Character::Clear();
	MergedMoves = 1;
}

void FSavedMove_CmcLab::CombineWith(const FSavedMove_Character* OldMove, ACharacter* InCharacter, APlayerController* PC, const FVector& OldStartLocation)
{
	// AllocateNewMove가 만든 이동만 온다.
	MergedMoves += static_cast<const FSavedMove_CmcLab*>(OldMove)->MergedMoves;
	FSavedMove_Character::CombineWith(OldMove, InCharacter, PC, OldStartLocation);
}

FSavedMovePtr FNetworkPredictionData_Client_CmcLab::AllocateNewMove()
{
	return FSavedMovePtr(new FSavedMove_CmcLab());
}

void UCmcLabCharacterMovementComponent::BeginPlay()
{
	Super::BeginPlay();
	const UGameInstance* GameInstance = GetWorld()->GetGameInstance();
	UCmcLabRunSubsystem* Subsystem = GameInstance ? GameInstance->GetSubsystem<UCmcLabRunSubsystem>() : nullptr;
	Lab = Subsystem && GetDefault<UCmcLabSettings>()->InstrumentEnabled ? Subsystem : nullptr;
}

FNetworkPredictionData_Client* UCmcLabCharacterMovementComponent::GetPredictionData_Client() const
{
	if (ClientPredictionData == nullptr && GetDefault<UCmcLabSettings>()->InstrumentEnabled)
	{
		const_cast<ThisClass*>(this)->ClientPredictionData = new FNetworkPredictionData_Client_CmcLab(*this);
	}
	return Super::GetPredictionData_Client();	// 이미 있으면 그대로 돌려준다(CMC.cpp:8535-8541).
}

bool UCmcLabCharacterMovementComponent::IsServerTarget() const
{
	return Lab && CharacterOwner && CharacterOwner->GetLocalRole() == ROLE_Authority
		&& CharacterOwner->GetRemoteRole() == ROLE_AutonomousProxy && !CharacterOwner->IsLocallyControlled();
}

bool UCmcLabCharacterMovementComponent::IsClientTarget() const
{
	return Lab && CharacterOwner && CharacterOwner->GetLocalRole() == ROLE_AutonomousProxy && IsNetMode(NM_Client);
}

FVector UCmcLabCharacterMovementComponent::ClientLocToWorld(const FVector& Reported, const UPrimitiveComponent* Base, FName BaseBone) const
{
	// CMC.cpp:9960-9968과 같은 변환이다.
	FVector World = Reported;
	if (MovementBaseUtility::UseRelativeLocation(Base))
	{
		MovementBaseUtility::TransformLocationToWorld(Base, BaseBone, Reported, World);
	}
	else
	{
		World = FRepMovement::RebaseOntoLocalOrigin(Reported, this);
	}
	return World;
}

// ---- 서버 ----

void UCmcLabCharacterMovementComponent::ServerMove_PerformMovement(const FCharacterNetworkMoveData& MoveData)
{
	if (!IsServerTarget() || !HasValidData())
	{
		Super::ServerMove_PerformMovement(MoveData);
		return;
	}
	const FNetworkPredictionData_Server_Character* ServerData = GetPredictionData_Server_Character();
	const float CurrentBefore = ServerData->CurrentClientTimeStamp;
	const double AccumulatedBefore = ServerData->ServerAccumulatedClientTimeStamp;

	FCmcSrvMoveRow Row;
	Row.ClientTs = MoveData.TimeStamp;
	Row.MoveType = MoveTypeName(MoveData.NetworkMoveType);
	Row.RawDt = MoveData.TimeStamp - CurrentBefore;
	Row.ClientLoc = ClientLocToWorld(MoveData.Location, MoveData.MovementBase, MoveData.MovementBaseBoneName);
	Row.Accel = MoveData.Acceleration;
	Row.ClientMode = MoveData.MovementMode;

	Super::ServerMove_PerformMovement(MoveData);

	Row.SimDt = static_cast<float>(ServerData->ServerAccumulatedClientTimeStamp - AccumulatedBefore);
	Row.Result = Row.SimDt > 0.f ? TEXT("processed")
		: ServerData->CurrentClientTimeStamp != CurrentBefore ? TEXT("zero_dt") : TEXT("rejected");
	Row.bDtClamped = Row.SimDt > 0.f && Row.SimDt < Row.RawDt;
	Row.ServerLocAfter = UpdatedComponent->GetComponentLocation();
	Row.ServerModeAfter = PackNetworkMovementMode();
	Row.MaxWalkSpeed = MaxWalkSpeed;
	Lab->AddRow(Lab->GetMoveTables().SrvMove, Row);
}

void UCmcLabCharacterMovementComponent::ServerMoveHandleClientError(float ClientTimeStamp, float DeltaTime, const FVector& Accel, const FVector& RelativeClientLocation, UPrimitiveComponent* ClientMovementBase, FName ClientBaseBoneName, uint8 ClientMovementMode)
{
	if (!IsServerTarget())
	{
		Super::ServerMoveHandleClientError(ClientTimeStamp, DeltaTime, Accel, RelativeClientLocation, ClientMovementBase, ClientBaseBoneName, ClientMovementMode);
		return;
	}
	const FNetworkPredictionData_Server_Character* ServerData = GetPredictionData_Server_Character();
	const FClientAdjustment& Slot = ServerData->PendingAdjustment;
	const float SlotTsBefore = Slot.TimeStamp;
	const bool bForceBefore = ServerData->bForceClientUpdate;
	const float LastUpdateBefore = ServerData->LastUpdateTime;
	const double WorldNow = GetWorld()->TimeSeconds;

	FCmcSrvJudgeRow Row;
	Row.ClientTs = ClientTimeStamp;
	Row.Dt = DeltaTime;
	Row.LocDiff = UpdatedComponent->GetComponentLocation() - ClientLocToWorld(RelativeClientLocation, ClientMovementBase, ClientBaseBoneName);
	Row.LocDiffSq = Row.LocDiff.SizeSquared();
	Row.LocDiffCm = Row.LocDiff.Size();
	Row.Mpes = GetDefault<AGameNetworkManager>()->MAXPOSITIONERRORSQUARED;
	Row.bModeMismatch = PackNetworkMovementMode() != ClientMovementMode;
	Row.SinceLastUpdateS = static_cast<float>(WorldNow - LastUpdateBefore);	// GNM.cpp:152와 같은 식
	Row.bUpdateTimeEqual = LastUpdateBefore == WorldNow;					// CMC.cpp:9950과 같은 비교(float를 double로 올린다)

	Probe = FJudgeProbe();
	Super::ServerMoveHandleClientError(ClientTimeStamp, DeltaTime, Accel, RelativeClientLocation, ClientMovementBase, ClientBaseBoneName, ClientMovementMode);

	const bool bWrote = Slot.TimeStamp == ClientTimeStamp;
	Row.bLarge = bWrote && bNetworkLargeClientCorrection;
	Row.Result = !bWrote ? TEXT("skipped_delay_bounds")
		: Slot.bAckGoodMove ? (Probe.bAuthoritative ? TEXT("client_authoritative") : TEXT("good"))
		: bForceBefore ? TEXT("force_client_update")
		: Probe.bExceeds ? TEXT("correction_decided")
		: Probe.bCheck ? TEXT("forced")
		: TEXT("unknown");
	if (bWrote)
	{
		if (SlotTsBefore > 0.f)
		{
			Row.bOverwrote = true;
			Row.OverwrittenTs = SlotTsBefore;
			Row.OverwrittenKind = SlotKind;
			Row.bOverwrittenSameFrame = SlotFrame == GFrameCounter;
		}
		SlotFrame = GFrameCounter;
		SlotKind = Row.Result;
	}
	Lab->AddRow(Lab->GetMoveTables().SrvJudge, Row);
}

bool UCmcLabCharacterMovementComponent::ServerCheckClientError(float ClientTimeStamp, float DeltaTime, const FVector& Accel, const FVector& ClientWorldLocation, const FVector& RelativeClientLocation, UPrimitiveComponent* ClientMovementBase, FName ClientBaseBoneName, uint8 ClientMovementMode)
{
	Probe.bCheck = Super::ServerCheckClientError(ClientTimeStamp, DeltaTime, Accel, ClientWorldLocation, RelativeClientLocation, ClientMovementBase, ClientBaseBoneName, ClientMovementMode);
	return Probe.bCheck;
}

bool UCmcLabCharacterMovementComponent::ServerExceedsAllowablePositionError(float ClientTimeStamp, float DeltaTime, const FVector& Accel, const FVector& ClientWorldLocation, const FVector& RelativeClientLocation, UPrimitiveComponent* ClientMovementBase, FName ClientBaseBoneName, uint8 ClientMovementMode)
{
	Probe.bExceeds = Super::ServerExceedsAllowablePositionError(ClientTimeStamp, DeltaTime, Accel, ClientWorldLocation, RelativeClientLocation, ClientMovementBase, ClientBaseBoneName, ClientMovementMode);
	return Probe.bExceeds;
}

bool UCmcLabCharacterMovementComponent::ServerShouldUseAuthoritativePosition(float ClientTimeStamp, float DeltaTime, const FVector& Accel, const FVector& ClientWorldLocation, const FVector& RelativeClientLocation, UPrimitiveComponent* ClientMovementBase, FName ClientBaseBoneName, uint8 ClientMovementMode)
{
	Probe.bAuthoritative = Super::ServerShouldUseAuthoritativePosition(ClientTimeStamp, DeltaTime, Accel, ClientWorldLocation, RelativeClientLocation, ClientMovementBase, ClientBaseBoneName, ClientMovementMode);
	return Probe.bAuthoritative;
}

void UCmcLabCharacterMovementComponent::SendClientAdjustment()
{
	if (!IsServerTarget() || !HasValidData())
	{
		Super::SendClientAdjustment();
		return;
	}
	const FClientAdjustment& Slot = GetPredictionData_Server_Character()->PendingAdjustment;
	const float AdjBefore = ServerLastClientAdjustmentTime;
	const float AckBefore = ServerLastClientGoodMoveAckTime;
	const float CurrentTime = GetWorld()->GetTimeSeconds();	// CMC.cpp:10788과 같이 float로 읽는다.
	const bool bHasJudge = Slot.TimeStamp > 0.f;
	const bool bAck = Slot.bAckGoodMove;

	FCmcSrvSendRow Row;
	Row.PendingTs = Slot.TimeStamp;
	Row.bAckGoodMove = bAck;
	Row.bLarge = bNetworkLargeClientCorrection;
	Row.SinceAdjS = CurrentTime - AdjBefore;
	Row.SinceAckS = CurrentTime - AckBefore;
	if (bHasJudge)
	{
		Row.ThresholdS = bAck ? NetworkMinTimeBetweenClientAckGoodMoves
			: bNetworkLargeClientCorrection	// CMC.cpp:10809-10811
				? FMath::Min(NetworkMinTimeBetweenClientAdjustmentsLargeCorrection, NetworkMinTimeBetweenClientAdjustments)
				: FMath::Max(NetworkMinTimeBetweenClientAdjustmentsLargeCorrection, NetworkMinTimeBetweenClientAdjustments);
	}
	if (bHasJudge && !bAck)
	{
		Row.NewLoc = Slot.NewLoc;
		Row.NewVel = Slot.NewVel;
		Row.NewMode = Slot.MovementMode;
	}

	Super::SendClientAdjustment();

	Row.Result = !bHasJudge ? TEXT("none")
		: bAck ? (ServerLastClientGoodMoveAckTime != AckBefore ? TEXT("ack_sent") : TEXT("ack_dropped"))
		: (ServerLastClientAdjustmentTime != AdjBefore ? TEXT("corr_sent") : TEXT("corr_dropped"));
	Lab->AddRow(Lab->GetMoveTables().SrvSend, Row);
}

bool UCmcLabCharacterMovementComponent::ForcePositionUpdate(float DeltaTime)
{
	if (!IsServerTarget() || !HasValidData())
	{
		return Super::ForcePositionUpdate(DeltaTime);
	}
	FCmcSrvForceRow Row;
	Row.ForceDt = DeltaTime;
	Row.LocBefore = UpdatedComponent->GetComponentLocation();
	Row.bDurationExceeded = GetPredictionData_Server_Character()->bForcedUpdateDurationExceeded;
	Row.bServerMoveOccurred = GetPredictionData_Server_Character()->ServerTimeStampLastServerMove != 0.f;

	Row.bDidUpdate = Super::ForcePositionUpdate(DeltaTime);

	Row.ClientTsAfter = GetPredictionData_Server_Character()->CurrentClientTimeStamp;
	Row.LocAfter = UpdatedComponent->GetComponentLocation();
	Lab->AddRow(Lab->GetMoveTables().SrvForce, Row);
	return Row.bDidUpdate;
}

// ---- 클라이언트 ----

void UCmcLabCharacterMovementComponent::RecordSentMove(int32 Seq, const TCHAR* MoveType, const FSavedMove_Character* Move, const FSavedMovePtr& LastAcked)
{
	if (!Move)
	{
		return;
	}
	FCmcCliSendRow Row;
	Row.RpcSeq = Seq;
	Row.MoveType = MoveType;
	Row.Ts = Move->TimeStamp;
	Row.Dt = Move->DeltaTime;
	Row.Accel = Move->Acceleration;
	Row.SavedEndLoc = Move->SavedLocation;
	Row.StartMode = Move->StartPackedMovementMode;
	Row.EndMode = Move->EndPackedMovementMode;
	Row.MergedMoves = static_cast<const FSavedMove_CmcLab*>(Move)->MergedMoves;
	Row.bImportant = LastAcked.IsValid() && Move->IsImportantMove(LastAcked);	// CMC.cpp:8698과 같은 조건
	Lab->AddRow(Lab->GetMoveTables().CliSend, Row);
}

void UCmcLabCharacterMovementComponent::CallServerMovePacked(const FSavedMove_Character* NewMove, const FSavedMove_Character* PendingMove, const FSavedMove_Character* OldMove)
{
	if (IsClientTarget())
	{
		const FSavedMovePtr& LastAcked = GetPredictionData_Client_Character()->LastAckedMove;
		++RpcSeq;
		RecordSentMove(RpcSeq, TEXT("New"), NewMove, LastAcked);
		RecordSentMove(RpcSeq, TEXT("Pending"), PendingMove, LastAcked);
		RecordSentMove(RpcSeq, TEXT("Old"), OldMove, LastAcked);
	}
	Super::CallServerMovePacked(NewMove, PendingMove, OldMove);
}

void UCmcLabCharacterMovementComponent::ClientHandleMoveResponse(const FCharacterMoveResponseDataContainer& MoveResponse)
{
	if (!IsClientTarget())
	{
		Super::ClientHandleMoveResponse(MoveResponse);
		return;
	}
	const FNetworkPredictionData_Client_Character* ClientData = GetPredictionData_Client_Character();
	FCmcCliRespRow Row;
	Row.Kind = MoveResponse.IsGoodMove() ? TEXT("ack") : TEXT("correction");
	Row.TargetTs = MoveResponse.ClientAdjustment.TimeStamp;
	Row.SavedBefore = ClientData->SavedMoves.Num();

	Super::ClientHandleMoveResponse(MoveResponse);

	Row.SavedAfter = ClientData->SavedMoves.Num();
	Lab->AddRow(Lab->GetMoveTables().CliResp, Row);
}

void UCmcLabCharacterMovementComponent::ClientAdjustPosition_Implementation(float TimeStamp, FVector NewLoc, FVector NewVel, UPrimitiveComponent* NewBase, FName NewBaseBoneName, bool bHasBase, bool bBaseRelativePosition, uint8 ServerMovementMode, TOptional<FRotator> OptionalRotation)
{
	if (!IsClientTarget() || !HasValidData())
	{
		Super::ClientAdjustPosition_Implementation(TimeStamp, NewLoc, NewVel, NewBase, NewBaseBoneName, bHasBase, bBaseRelativePosition, ServerMovementMode, OptionalRotation);
		return;
	}
	const FNetworkPredictionData_Client_Character* ClientData = GetPredictionData_Client_Character();
	FCmcCliAdjustRow Row;
	Row.TargetTs = TimeStamp;
	Row.bFound = ClientData->GetSavedMoveIndex(TimeStamp) != INDEX_NONE;
	Row.BeforeLoc = UpdatedComponent->GetComponentLocation();
	Row.NewLoc = NewLoc;
	Row.NewVel = NewVel;
	Row.NewMode = ServerMovementMode;
	Row.SavedBefore = ClientData->SavedMoves.Num();
	const bool bNewBatch = !ClientData->bUpdatePosition;

	Super::ClientAdjustPosition_Implementation(TimeStamp, NewLoc, NewVel, NewBase, NewBaseBoneName, bHasBase, bBaseRelativePosition, ServerMovementMode, OptionalRotation);

	if (Row.bFound)
	{
		BatchSeq += bNewBatch ? 1 : 0;
		BatchCorrections = bNewBatch ? 1 : BatchCorrections + 1;
		BatchTargetTs = TimeStamp;
		Row.BatchSeq = BatchSeq;
	}
	Row.AfterLoc = UpdatedComponent->GetComponentLocation();
	Row.SavedAfter = ClientData->SavedMoves.Num();
	Lab->AddRow(Lab->GetMoveTables().CliAdjust, Row);
}

bool UCmcLabCharacterMovementComponent::ClientUpdatePositionAfterServerUpdate()
{
	if (!IsClientTarget() || !HasValidData() || !GetPredictionData_Client_Character()->bUpdatePosition)
	{
		return Super::ClientUpdatePositionAfterServerUpdate();
	}
	const FNetworkPredictionData_Client_Character* ClientData = GetPredictionData_Client_Character();
	FCmcCliReplayRow Row;
	Row.BatchSeq = BatchSeq;
	Row.TargetTs = BatchTargetTs;
	Row.Corrections = BatchCorrections;
	Row.ReplayCount = ClientData->SavedMoves.Num();
	if (Row.ReplayCount > 0)
	{
		Row.FirstTs = ClientData->SavedMoves[0]->TimeStamp;
		Row.LastTs = ClientData->SavedMoves.Last()->TimeStamp;
	}
	Row.BeforeLoc = UpdatedComponent->GetComponentLocation();

	Row.bReturned = Super::ClientUpdatePositionAfterServerUpdate();

	Row.AfterLoc = UpdatedComponent->GetComponentLocation();
	Lab->AddRow(Lab->GetMoveTables().CliReplay, Row);
	return Row.bReturned;
}
