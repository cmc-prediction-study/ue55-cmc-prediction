#pragma once

#include "CoreMinimal.h"

/** 매 프레임. 분석에서 클라이언트 qpc를 서버 world_s로 바꾸는 기준표다. 호스트 표가 기준이다. */
struct FCmcFrameRow
{
	float DeltaS = 0.f;
	double RealDeltaS = 0.0;
	const TCHAR* Phase = TEXT("");

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("delta_s"), DeltaS);
		Cell(TEXT("real_delta_s"), RealDeltaS);
		Cell(TEXT("trial_phase"), Phase);
	}
};

/** NetSampleSeconds마다. */
struct FCmcNetRow
{
	float ExactPingMs = 0.f;
	float AvgLagS = 0.f;
	int32 StatPingMs = 0;	// stat net 표시값과 같은 계산
	const TCHAR* Phase = TEXT("");

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("exact_ping_ms"), ExactPingMs);
		Cell(TEXT("avg_lag_s"), AvgLagS);
		Cell(TEXT("stat_ping_ms"), StatPingMs);
		Cell(TEXT("trial_phase"), Phase);
	}
};

/** 드문 사건. Event는 문자열 리터럴만 넘긴다. */
struct FCmcEventRow
{
	const TCHAR* Event = TEXT("");
	double Value = 0.0;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("event"), Event);
		Cell(TEXT("value"), Value);
	}
};

/** 시행 시작 때 한 번. */
struct FCmcRunInfoRow
{
	FString RunId, Settings, EngineVersion, CommandLine, PawnType, PawnClass, CmcClass, BaseName, BaseMobility, LocalPawn, ViewTarget;
	float MaxFps = 0.f, VSync = 0.f;
	float MaxPositionErrorSquared = 0.f;
	float AdjustmentInterval = -1.f, AdjustmentIntervalLarge = -1.f, LargeCorrectionDistance = -1.f;
	float MaxWalkSpeed = -1.f, CapsuleRadius = -1.f, CapsuleHalfHeight = -1.f;
	float MaxAcceleration = -1.f, BrakingDeceleration = -1.f, GroundFriction = -1.f, BrakingFrictionFactor = -1.f;
	FVector PawnLoc = FVector::ZeroVector;
	int32 NetSpeed = 0, PktLagMs = -1, PktLossPct = -1, PawnsInWorld = 0;
	bool bIris = false, bLocalHasPawn = false;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("run_id"), RunId);
		Cell(TEXT("max_fps"), MaxFps);
		Cell(TEXT("vsync"), VSync);
		Cell(TEXT("mpes_cm2"), MaxPositionErrorSquared);
		Cell(TEXT("adj_interval_s"), AdjustmentInterval);
		Cell(TEXT("adj_interval_large_s"), AdjustmentIntervalLarge);
		Cell(TEXT("large_correction_cm"), LargeCorrectionDistance);
		Cell(TEXT("max_walk_speed"), MaxWalkSpeed);
		Cell(TEXT("max_acceleration"), MaxAcceleration);
		Cell(TEXT("braking_deceleration"), BrakingDeceleration);
		Cell(TEXT("ground_friction"), GroundFriction);
		Cell(TEXT("braking_friction_factor"), BrakingFrictionFactor);
		Cell(TEXT("pawn_loc_x"), PawnLoc.X);
		Cell(TEXT("pawn_loc_y"), PawnLoc.Y);
		Cell(TEXT("pawn_loc_z"), PawnLoc.Z);
		Cell(TEXT("capsule_radius_cm"), CapsuleRadius);
		Cell(TEXT("capsule_half_height_cm"), CapsuleHalfHeight);
		Cell(TEXT("pawn_type"), PawnType);
		Cell(TEXT("pawn_class"), PawnClass);
		Cell(TEXT("cmc_class"), CmcClass);
		Cell(TEXT("base_name"), BaseName);
		Cell(TEXT("base_mobility"), BaseMobility);
		Cell(TEXT("net_speed"), NetSpeed);
		Cell(TEXT("pkt_lag_oneway_ms"), PktLagMs);
		Cell(TEXT("pkt_loss_pct"), PktLossPct);
		Cell(TEXT("iris"), bIris);
		Cell(TEXT("local_has_pawn"), bLocalHasPawn);
		Cell(TEXT("local_pawn"), LocalPawn);
		Cell(TEXT("pawns_in_world"), PawnsInWorld);
		Cell(TEXT("view_target"), ViewTarget);
		Cell(TEXT("engine_version"), EngineVersion);
		Cell(TEXT("settings"), Settings);
		Cell(TEXT("command_line"), CommandLine);
	}
};

/** ServerMove_PerformMovement마다. 받은 이동 하나에 한 행이다. */
struct FCmcSrvMoveRow
{
	float ClientTs = 0.f;
	const TCHAR* MoveType = TEXT("");
	const TCHAR* Result = TEXT("");
	float RawDt = 0.f;
	float SimDt = 0.f;
	bool bDtClamped = false;
	FVector ClientLoc = FVector::ZeroVector;
	FVector ServerLocAfter = FVector::ZeroVector;
	FVector Accel = FVector::ZeroVector;
	int32 ClientMode = 0;
	int32 ServerModeAfter = 0;
	float MaxWalkSpeed = 0.f;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("client_ts"), ClientTs);
		Cell(TEXT("move_type"), MoveType);
		Cell(TEXT("result"), Result);
		Cell(TEXT("raw_dt"), RawDt);
		Cell(TEXT("sim_dt"), SimDt);
		Cell(TEXT("dt_clamped"), bDtClamped);
		Cell(TEXT("client_loc_x"), ClientLoc.X);
		Cell(TEXT("client_loc_y"), ClientLoc.Y);
		Cell(TEXT("client_loc_z"), ClientLoc.Z);
		Cell(TEXT("server_loc_after_x"), ServerLocAfter.X);
		Cell(TEXT("server_loc_after_y"), ServerLocAfter.Y);
		Cell(TEXT("server_loc_after_z"), ServerLocAfter.Z);
		Cell(TEXT("accel_x"), Accel.X);
		Cell(TEXT("accel_y"), Accel.Y);
		Cell(TEXT("accel_z"), Accel.Z);
		Cell(TEXT("client_mode"), ClientMode);
		Cell(TEXT("server_mode_after"), ServerModeAfter);
		Cell(TEXT("max_walk_speed"), MaxWalkSpeed);
	}
};

/** ServerMoveHandleClientError마다. NewMove만 온다. */
struct FCmcSrvJudgeRow
{
	float ClientTs = 0.f;
	float Dt = 0.f;
	FVector LocDiff = FVector::ZeroVector;
	double LocDiffSq = 0.0;
	double LocDiffCm = 0.0;
	float Mpes = 0.f;
	bool bModeMismatch = false;
	bool bLarge = false;
	const TCHAR* Result = TEXT("");
	bool bOverwrote = false;
	float OverwrittenTs = -1.f;
	const TCHAR* OverwrittenKind = TEXT("");
	bool bOverwrittenSameFrame = false;
	float SinceLastUpdateS = 0.f;
	bool bUpdateTimeEqual = false;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("client_ts"), ClientTs);
		Cell(TEXT("dt"), Dt);
		Cell(TEXT("loc_diff_x"), LocDiff.X);
		Cell(TEXT("loc_diff_y"), LocDiff.Y);
		Cell(TEXT("loc_diff_z"), LocDiff.Z);
		Cell(TEXT("loc_diff_sq"), LocDiffSq);
		Cell(TEXT("loc_diff_cm"), LocDiffCm);
		Cell(TEXT("mpes_cm2"), Mpes);
		Cell(TEXT("mode_mismatch"), bModeMismatch);
		Cell(TEXT("large_correction"), bLarge);
		Cell(TEXT("result"), Result);
		Cell(TEXT("overwrote"), bOverwrote);
		Cell(TEXT("overwritten_ts"), OverwrittenTs);
		Cell(TEXT("overwritten_kind"), OverwrittenKind);
		Cell(TEXT("overwritten_same_frame"), bOverwrittenSameFrame);
		Cell(TEXT("since_last_update_s"), SinceLastUpdateS);
		Cell(TEXT("update_time_equal"), bUpdateTimeEqual);
	}
};

/** SendClientAdjustment 호출마다. 호출이 없는 프레임은 frame 표와 대조해 찾는다. */
struct FCmcSrvSendRow
{
	const TCHAR* Result = TEXT("");
	float PendingTs = 0.f;
	bool bAckGoodMove = false;
	bool bLarge = false;
	float ThresholdS = -1.f;
	float SinceAdjS = 0.f;
	float SinceAckS = 0.f;
	FVector NewLoc = FVector::ZeroVector;
	FVector NewVel = FVector::ZeroVector;
	int32 NewMode = 0;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("result"), Result);
		Cell(TEXT("pending_ts"), PendingTs);
		Cell(TEXT("ack_good_move"), bAckGoodMove);
		Cell(TEXT("large_correction"), bLarge);
		Cell(TEXT("threshold_s"), ThresholdS);
		Cell(TEXT("since_adj_s"), SinceAdjS);
		Cell(TEXT("since_ack_s"), SinceAckS);
		Cell(TEXT("new_loc_x"), NewLoc.X);
		Cell(TEXT("new_loc_y"), NewLoc.Y);
		Cell(TEXT("new_loc_z"), NewLoc.Z);
		Cell(TEXT("new_vel_x"), NewVel.X);
		Cell(TEXT("new_vel_y"), NewVel.Y);
		Cell(TEXT("new_vel_z"), NewVel.Z);
		Cell(TEXT("new_mode"), NewMode);
	}
};

/** ForcePositionUpdate 호출마다. */
struct FCmcSrvForceRow
{
	float ForceDt = 0.f;
	bool bDidUpdate = false;
	bool bDurationExceeded = false;
	bool bServerMoveOccurred = false;
	float ClientTsAfter = 0.f;
	FVector LocBefore = FVector::ZeroVector;
	FVector LocAfter = FVector::ZeroVector;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("force_dt"), ForceDt);
		Cell(TEXT("did_update"), bDidUpdate);
		Cell(TEXT("duration_exceeded"), bDurationExceeded);
		Cell(TEXT("server_move_occurred"), bServerMoveOccurred);
		Cell(TEXT("client_ts_after"), ClientTsAfter);
		Cell(TEXT("loc_before_x"), LocBefore.X);
		Cell(TEXT("loc_before_y"), LocBefore.Y);
		Cell(TEXT("loc_before_z"), LocBefore.Z);
		Cell(TEXT("loc_after_x"), LocAfter.X);
		Cell(TEXT("loc_after_y"), LocAfter.Y);
		Cell(TEXT("loc_after_z"), LocAfter.Z);
	}
};

/** CallServerMovePacked에 실린 이동마다. 한 RPC에 최대 3행이다. */
struct FCmcCliSendRow
{
	int32 RpcSeq = 0;
	const TCHAR* MoveType = TEXT("");
	float Ts = 0.f;
	float Dt = 0.f;
	FVector Accel = FVector::ZeroVector;
	FVector SavedEndLoc = FVector::ZeroVector;
	int32 StartMode = 0;
	int32 EndMode = 0;
	int32 MergedMoves = 1;
	bool bImportant = false;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("rpc_seq"), RpcSeq);
		Cell(TEXT("move_type"), MoveType);
		Cell(TEXT("ts"), Ts);
		Cell(TEXT("dt"), Dt);
		Cell(TEXT("accel_x"), Accel.X);
		Cell(TEXT("accel_y"), Accel.Y);
		Cell(TEXT("accel_z"), Accel.Z);
		Cell(TEXT("saved_end_loc_x"), SavedEndLoc.X);
		Cell(TEXT("saved_end_loc_y"), SavedEndLoc.Y);
		Cell(TEXT("saved_end_loc_z"), SavedEndLoc.Z);
		Cell(TEXT("start_mode"), StartMode);
		Cell(TEXT("end_mode"), EndMode);
		Cell(TEXT("combined"), MergedMoves > 1);
		Cell(TEXT("merged_moves"), MergedMoves);
		Cell(TEXT("important"), bImportant);
	}
};

/** ClientHandleMoveResponse마다. */
struct FCmcCliRespRow
{
	const TCHAR* Kind = TEXT("");
	float TargetTs = 0.f;
	int32 SavedBefore = 0;
	int32 SavedAfter = 0;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("kind"), Kind);
		Cell(TEXT("target_ts"), TargetTs);
		Cell(TEXT("saved_before"), SavedBefore);
		Cell(TEXT("saved_after"), SavedAfter);
	}
};

/** ClientAdjustPosition_Implementation마다. */
struct FCmcCliAdjustRow
{
	float TargetTs = 0.f;
	bool bFound = false;
	int32 BatchSeq = 0;
	FVector BeforeLoc = FVector::ZeroVector;
	FVector NewLoc = FVector::ZeroVector;
	FVector NewVel = FVector::ZeroVector;
	int32 NewMode = 0;
	FVector AfterLoc = FVector::ZeroVector;
	int32 SavedBefore = 0;
	int32 SavedAfter = 0;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("target_ts"), TargetTs);
		Cell(TEXT("found"), bFound);
		Cell(TEXT("batch_seq"), BatchSeq);
		Cell(TEXT("before_loc_x"), BeforeLoc.X);
		Cell(TEXT("before_loc_y"), BeforeLoc.Y);
		Cell(TEXT("before_loc_z"), BeforeLoc.Z);
		Cell(TEXT("new_loc_x"), NewLoc.X);
		Cell(TEXT("new_loc_y"), NewLoc.Y);
		Cell(TEXT("new_loc_z"), NewLoc.Z);
		Cell(TEXT("new_vel_x"), NewVel.X);
		Cell(TEXT("new_vel_y"), NewVel.Y);
		Cell(TEXT("new_vel_z"), NewVel.Z);
		Cell(TEXT("new_mode"), NewMode);
		Cell(TEXT("after_loc_x"), AfterLoc.X);
		Cell(TEXT("after_loc_y"), AfterLoc.Y);
		Cell(TEXT("after_loc_z"), AfterLoc.Z);
		Cell(TEXT("saved_before"), SavedBefore);
		Cell(TEXT("saved_after"), SavedAfter);
	}
};

/** bUpdatePosition이 참이었던 ClientUpdatePositionAfterServerUpdate마다. */
struct FCmcCliReplayRow
{
	int32 BatchSeq = 0;
	float TargetTs = -1.f;
	int32 Corrections = 0;
	int32 ReplayCount = 0;
	float FirstTs = -1.f;
	float LastTs = -1.f;
	FVector BeforeLoc = FVector::ZeroVector;
	FVector AfterLoc = FVector::ZeroVector;
	bool bReturned = false;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("batch_seq"), BatchSeq);
		Cell(TEXT("target_ts"), TargetTs);
		Cell(TEXT("corrections"), Corrections);
		Cell(TEXT("replay_count"), ReplayCount);
		Cell(TEXT("first_ts"), FirstTs);
		Cell(TEXT("last_ts"), LastTs);
		Cell(TEXT("before_loc_x"), BeforeLoc.X);
		Cell(TEXT("before_loc_y"), BeforeLoc.Y);
		Cell(TEXT("before_loc_z"), BeforeLoc.Z);
		Cell(TEXT("after_loc_x"), AfterLoc.X);
		Cell(TEXT("after_loc_y"), AfterLoc.Y);
		Cell(TEXT("after_loc_z"), AfterLoc.Z);
		Cell(TEXT("returned"), bReturned);
	}
};

/** MaxWalkSpeed를 바꿀 때마다. Action은 on/off. 유지형의 PulseIndex는 0, 펄스는 1부터다. */
struct FCmcSrvInjectRow
{
	const TCHAR* Mode = TEXT("");
	const TCHAR* Action = TEXT("");
	int32 PulseIndex = 0;
	float PrevSpeed = 0.f;
	float NewSpeed = 0.f;
	double ScheduledS = 0.0;
	double ElapsedS = 0.0;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("mode"), Mode);
		Cell(TEXT("action"), Action);
		Cell(TEXT("pulse_index"), PulseIndex);
		Cell(TEXT("prev_speed"), PrevSpeed);
		Cell(TEXT("new_speed"), NewSpeed);
		Cell(TEXT("scheduled_s"), ScheduledS);
		Cell(TEXT("elapsed_s"), ElapsedS);
	}
};

/** 재생 프레임마다. Pending은 바인딩이 끝난 뒤, CMC가 소비하기 전의 입력 벡터다. */
struct FCmcCliInputRow
{
	double TS = 0.0;
	int32 RowIndex = 0;
	float MoveFwd = 0.f;
	float MoveRight = 0.f;
	float YawDeg = 0.f;
	FVector Pending = FVector::ZeroVector;
	bool bInputLeak = false;
	float ClientMaxWalkSpeed = 0.f;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("t_s"), TS);
		Cell(TEXT("row_index"), RowIndex);
		Cell(TEXT("move_fwd"), MoveFwd);
		Cell(TEXT("move_right"), MoveRight);
		Cell(TEXT("yaw_deg"), YawDeg);
		Cell(TEXT("pending_x"), Pending.X);
		Cell(TEXT("pending_y"), Pending.Y);
		Cell(TEXT("pending_z"), Pending.Z);
		Cell(TEXT("input_leak"), bInputLeak);
		Cell(TEXT("client_max_walk_speed"), ClientMaxWalkSpeed);
	}
};

/** 클라이언트 매 프레임, 틱 끝. 그 프레임에 그리는 폰 위치다. 두 폰 공통. */
struct FCmcCliPoseRow
{
	const TCHAR* PawnType = TEXT("");
	FVector Loc = FVector::ZeroVector;
	FVector Vel = FVector::ZeroVector;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("pawn_type"), PawnType);
		Cell(TEXT("loc_x"), Loc.X);
		Cell(TEXT("loc_y"), Loc.Y);
		Cell(TEXT("loc_z"), Loc.Z);
		Cell(TEXT("vel_x"), Vel.X);
		Cell(TEXT("vel_y"), Vel.Y);
		Cell(TEXT("vel_z"), Vel.Z);
	}
};

/** 기준 폰. 클라이언트가 입력을 보낼 때마다. */
struct FCmcBaseCliSendRow
{
	int32 Seq = 0;
	FVector Input = FVector::ZeroVector;
	float YawDeg = 0.f;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("seq"), Seq);
		Cell(TEXT("input_x"), Input.X);
		Cell(TEXT("input_y"), Input.Y);
		Cell(TEXT("input_z"), Input.Z);
		Cell(TEXT("yaw_deg"), YawDeg);
	}
};

/** 기준 폰. 서버가 입력을 적용한 프레임마다. */
struct FCmcBaseSrvApplyRow
{
	int32 Seq = 0;
	int32 ReceivedThisFrame = 0;
	int32 DroppedTotal = 0;
	double ClientQpcS = 0.0;
	double RecvQpcS = 0.0;
	FVector Input = FVector::ZeroVector;
	float YawDeg = 0.f;
	float DtS = 0.f;
	FVector Loc = FVector::ZeroVector;
	FVector Vel = FVector::ZeroVector;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("seq"), Seq);
		Cell(TEXT("received_this_frame"), ReceivedThisFrame);
		Cell(TEXT("dropped_total"), DroppedTotal);
		Cell(TEXT("client_qpc_s"), ClientQpcS);
		Cell(TEXT("recv_qpc_s"), RecvQpcS);
		Cell(TEXT("input_x"), Input.X);
		Cell(TEXT("input_y"), Input.Y);
		Cell(TEXT("input_z"), Input.Z);
		Cell(TEXT("yaw_deg"), YawDeg);
		Cell(TEXT("dt_s"), DtS);
		Cell(TEXT("loc_x"), Loc.X);
		Cell(TEXT("loc_y"), Loc.Y);
		Cell(TEXT("loc_z"), Loc.Z);
		Cell(TEXT("vel_x"), Vel.X);
		Cell(TEXT("vel_y"), Vel.Y);
		Cell(TEXT("vel_z"), Vel.Z);
	}
};

/** 기준 폰. 클라이언트가 상태를 받을 때마다. */
struct FCmcBaseCliRecvRow
{
	double ServerWorldS = 0.0;
	FVector Loc = FVector::ZeroVector;
	FVector Vel = FVector::ZeroVector;
	int32 LastSeq = 0;
	bool bDropped = false;

	template <typename V> void Visit(V&& Cell) const
	{
		Cell(TEXT("server_world_s"), ServerWorldS);
		Cell(TEXT("loc_x"), Loc.X);
		Cell(TEXT("loc_y"), Loc.Y);
		Cell(TEXT("loc_z"), Loc.Z);
		Cell(TEXT("vel_x"), Vel.X);
		Cell(TEXT("vel_y"), Vel.Y);
		Cell(TEXT("vel_z"), Vel.Z);
		Cell(TEXT("last_seq"), LastSeq);
		Cell(TEXT("dropped"), bDropped);
	}
};
