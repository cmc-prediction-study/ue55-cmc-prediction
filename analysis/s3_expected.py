"""S3 보고 3절과 results/S3_crosscheck.md의 수치. (회차, per_run 열, 값, 비교 자릿수)."""
_SIX = ("s3_force_logs", "s3_input_force_logs", "s3_host30_force_logs", "s3_adj02", "s3_loss5", "s3_loss30")

EXPECTED = [
    # 손실
    ("s3_loss5", "rpcs", 1739, 0), ("s3_loss5", "rpc_lost", 86, 0), ("s3_loss5", "rpc_loss_pct", 4.95, 2),
    ("s3_loss30", "rpcs", 1740, 0), ("s3_loss30", "rpc_lost", 545, 0), ("s3_loss30", "rpc_loss_pct", 31.32, 2),
    ("s3_loss30", "loss_recovered", 16, 0),
    # 판정과 전송 (s3_force_logs)
    ("s3_force_logs", "corr_forced", 150, 0), ("s3_force_logs", "judge_good", 1623, 0), ("s3_force_logs", "skipped_same_frame", 27, 0),
    ("s3_force_logs", "send_none", 343, 0), ("s3_force_logs", "ack_sent", 277, 0), ("s3_force_logs", "ack_dropped", 1030, 0),
    ("s3_force_logs", "corr_sent", 103, 0), ("s3_force_logs", "corr_dropped", 47, 0),
    # 전송 규칙 (보낸 699, 버린 878)
    *[(run, "gap_le_threshold", 0, 0) for run in _SIX], *[(run, "drop_gt_threshold", 0, 0) for run in _SIX],
    ("s3_input_force_logs", "corr_sent", 118, 0), ("s3_host30_force_logs", "corr_sent", 108, 0), ("s3_adj02", "corr_sent", 92, 0),
    ("s3_loss5", "corr_sent", 59, 0), ("s3_loss30", "corr_sent", 219, 0),
    ("s3_input_force_logs", "corr_dropped", 98, 0), ("s3_host30_force_logs", "corr_dropped", 44, 0), ("s3_adj02", "corr_dropped", 90, 0),
    ("s3_loss5", "corr_dropped", 136, 0), ("s3_loss30", "corr_dropped", 463, 0),
    ("s3_loss30", "corr_large", 91, 0),
    # 판정 대조, 호출 안 된 프레임
    *[(run, "below_mpes_corrections", 0, 0) for run in _SIX], *[(run, "good_above_mpes", 0, 0) for run in _SIX],
    *[(run, "frames_without_call", 0, 0) for run in _SIX],
    # 같은 프레임 우회
    ("s3_force_logs", "skipped_after_correction", 27, 0), ("s3_input_force_logs", "skipped_after_correction", 58, 0),
    ("s3_adj02", "skipped_after_correction", 42, 0), ("s3_cli120_logs", "skipped_after_correction", 49, 0),
    ("s3_loss5", "skipped_after_correction", 48, 0), ("s3_host30_force_logs", "skipped_after_correction", 102, 0),
    *[(run, "judged_after_correction", 0, 0) for run in _SIX if run != "s3_loss30"],
    # 재실행 (results/S3_crosscheck.md H2 계산 경로 시험)
    ("s3_force_logs", "replay_median", 8, 0), ("s3_force_logs", "replay_max", 9, 0), ("s3_host30_force_logs", "replay_max", 9, 0),
    ("s3_input_force_logs", "replay_median", 8, 0), ("s3_input_force_logs", "post_error_cm_max", 8.59, 2), ("s3_input_force_logs", "screen_cm_p95", 5.11, 2),
    ("s3_input_force_logs", "screen_cm_max", 10.44, 2), ("s3_cli120_logs", "post_error_cm_max", 9.53, 2), ("s3_cli120_logs", "screen_cm_max", 11.70, 2),
    ("s3_loss5", "post_error_cm_p95", 2.18, 2), ("s3_loss5", "post_error_cm_max", 9.74, 2), ("s3_loss5", "post_error_missing", 2, 0),
    ("s3_loss5", "screen_cm_median", 2.42, 2), ("s3_loss5", "screen_cm_p95", 11.04, 2), ("s3_loss5", "screen_cm_max", 13.03, 2),
    ("s3_loss30", "post_error_cm_median", 1.49, 2), ("s3_loss30", "post_error_cm_p95", 12.27, 2), ("s3_loss30", "post_error_cm_max", 24.94, 2),
    ("s3_loss30", "post_error_missing", 53, 0), ("s3_loss30", "screen_cm_median", 3.25, 2), ("s3_loss30", "screen_cm_p95", 26.66, 2), ("s3_loss30", "screen_cm_max", 38.49, 2),
    # 왕복(평균), 프레임
    ("s3_on_1", "rtt_mean_ms", 135.0, 1), ("s3_input_on", "rtt_mean_ms", 138.0, 1), ("s3_off_1", "rtt_mean_ms", 136.7, 1), ("s2_base", "rtt_mean_ms", 135.3, 1),
    ("s3_on_1", "host_frame_median_ms", 16.67, 2), ("s3_on_1", "host_frame_max_ms", 17.13, 2), ("s3_on_2", "host_frame_max_ms", 17.57, 2),
    ("s3_input_off", "host_frame_max_ms", 25.63, 2), ("s3_input_off", "host_over_25ms", 1, 0), ("s2_base", "host_frame_max_ms", 17.66, 2),
    # 포그라운드 (S2 보고 3절: 시행 내내 클라이언트. s3_loss5는 Code.exe, Discord.exe만)
    ("s2_base", "fg_left_ratio", 0.0, 2), ("s3_loss5", "fg_left_ratio", 1.0, 2),
    # 시각 정렬
    ("s2_base", "align_start_rpc_ms", 80.0, 1), ("s2_base", "align_end_rpc_ms", 77.3, 1), ("s2_base", "align_report_rpc_ms", 66.1, 1),
    ("s2_stress", "align_start_rpc_ms", 123.4, 1), ("s2_stress", "align_report_rpc_ms", 364.1, 1),
    ("s3_on_1", "align_start_rpc_ms", 68.2, 1), ("s3_on_2", "align_start_rpc_ms", 61.9, 1), ("s3_off_1", "align_start_rpc_ms", 80.0, 1),
]
