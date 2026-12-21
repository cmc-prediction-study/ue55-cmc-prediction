"""지표 함수 단위 시험. 작은 합성 표로 답을 손으로 계산할 수 있게 만든다."""
import json
import math

import numpy as np
import pandas as pd
import pytest
import yaml
from matplotlib import image

from analysis import align, block_e, common, conditions, criteria, figures, h1, h2, h3, h4, tables


def host_frame():
    return pd.DataFrame({"qpc_s": [100.0, 100.5, 101.0], "world_s": [10.0, 10.5, 11.0]})


def test_align_interpolates_between_frames():
    assert align.to_server_world([100.25, 100.75], host_frame()) == pytest.approx([10.25, 10.75])


def test_align_counts_rows_outside_host_table():
    assert align.out_of_range([99.0, 100.5, 101.5], host_frame()) == 2


def move_row(stamp, kind, result, x):
    return {"client_ts": stamp, "move_type": kind, "result": result, "server_loc_after_x": x, "server_loc_after_y": 0.0, "server_loc_after_z": 0.0}


def replay_row(stamp, count=8):
    return {"last_ts": stamp, "replay_count": count, "after_loc_x": 10.0, "after_loc_y": 0.0, "after_loc_z": 0.0}


def test_pair_uses_same_stamp_and_processed_row():
    move = pd.DataFrame([move_row("1.5", "New", "processed", 12.0), move_row("1.5", "Old", "rejected", 99.0)])
    out = h2.pair_replay_errors(pd.DataFrame([replay_row("1.5")]), move)
    assert out["post_error_cm"].iloc[0] == pytest.approx(2.0)
    assert out["post_error_status"].iloc[0] == "ok"


def test_pair_compares_stamps_as_text():
    """%.9g 문자열이 같아야 같은 이동이다. 1.50은 1.5와 다른 행이다."""
    move = pd.DataFrame([move_row("1.50", "New", "processed", 12.0)])
    assert h2.pair_replay_errors(pd.DataFrame([replay_row("1.5")]), move)["post_error_status"].iloc[0] == "no_server_row"


@pytest.mark.parametrize("rows, status", [([], "no_server_row"), ([move_row("1.5", "Old", "rejected", 99.0)], "not_processed"),
                                          ([move_row("1.5", "New", "zero_dt", 99.0)], "not_processed")])
def test_pair_reports_why_it_cannot_compute(rows, status):
    move = pd.DataFrame(rows, columns=list(move_row("", "", "", 0.0)))
    out = h2.pair_replay_errors(pd.DataFrame([replay_row("1.5")]), move)
    assert out["post_error_status"].iloc[0] == status and math.isnan(out["post_error_cm"].iloc[0])


def test_pair_skips_empty_replay():
    move = pd.DataFrame(columns=list(move_row("", "", "", 0.0)))
    assert h2.pair_replay_errors(pd.DataFrame([replay_row("-1", 0)]), move)["post_error_status"].iloc[0] == "no_replay"


def test_pair_prefers_new_over_old_when_both_processed():
    move = pd.DataFrame([move_row("1.5", "Old", "processed", 30.0), move_row("1.5", "New", "processed", 11.0)])
    assert h2.pair_replay_errors(pd.DataFrame([replay_row("1.5")]), move)["post_error_cm"].iloc[0] == pytest.approx(1.0)


def test_screen_distance_uses_first_correction_of_batch():
    adjust = pd.DataFrame({"found": [1, 1], "batch_seq": [7, 7], "qpc_s": [1.0, 2.0], "before_loc_x": [0.0, 100.0],
                           "before_loc_y": [0.0, 0.0], "before_loc_z": [0.0, 0.0]})
    replay = pd.DataFrame([{"batch_seq": 7, "after_loc_x": 3.0, "after_loc_y": 4.0, "after_loc_z": 0.0}])
    assert h2.screen_distance(replay, adjust).iloc[0] == pytest.approx(5.0)


def test_extra_corrections_counts_inside_window_only():
    out = h2.extra_corrections([0.0, 0.117, 0.234, 1.0, 2.0], 0.15)
    assert out["first_index"].tolist() == [0, 3, 4]
    assert out["extra"].tolist() == [1, 0, 0]


def test_fit_line_recovers_slope():
    fit = h2.fit_line([0, 100, 200, 400], [2, 8, 14, 26])
    assert fit["slope_per_100ms"] == pytest.approx(6.0) and fit["r2"] == pytest.approx(1.0)


def rpcs(lost, accel_x=None, important=None):
    count = len(lost)
    accel_x = accel_x or [1500.0] * count
    return pd.DataFrame({"ts": [str(i) for i in range(count)], "lost": lost, "recovered": [False] * count, "accel_x": accel_x,
                         "accel_y": [0.0] * count, "accel_z": [0.0] * count, "important": important or [0] * count})


def test_rpc_table_matches_loss_report_definition():
    send = pd.DataFrame({"move_type": ["New", "New", "New", "Old"], "ts": ["1", "2", "3", "1"], "important": [0, 0, 0, 0]})
    move = pd.DataFrame({"move_type": ["New", "Old"], "client_ts": ["1", "2"], "result": ["processed", "processed"]})
    out = h3.rpc_table(send, move, 0.0, 10.0)
    assert out["lost"].tolist() == [False, True, True] and out["recovered"].tolist() == [False, True, False]


def test_rpc_table_cuts_by_window():
    send = pd.DataFrame({"move_type": ["New", "New"], "ts": ["1", "9"], "important": [0, 0]})
    move = pd.DataFrame({"move_type": ["New"], "client_ts": ["1"], "result": ["processed"]})
    assert h3.rpc_table(send, move, 0.0, 5.0)["ts"].tolist() == ["1"]


def test_loss_events_group_consecutive_and_find_change():
    table = rpcs([False, True, True, False, True, False], accel_x=[1500, 1500, 1500, -1500, 1500, 1500])
    events = h3.loss_events(table, 5.0)
    assert events["length"].tolist() == [2, 1] and events["next"].tolist() == [3, 5]
    assert events["changed_direct"].tolist() == [True, False]


def test_loss_events_ack_is_first_important_transition():
    table = rpcs([False, True, False, True, False], important=[0, 0, 1, 1, 1])
    assert h3.loss_events(table, 5.0)["changed_ack"].tolist() == [True, False]


def test_loss_at_end_has_no_next_move():
    events = h3.loss_events(rpcs([False, True]), 5.0)
    assert events["next"].tolist() == [-1] and events["changed_direct"].tolist() == [False]


def test_angle_treats_stop_start_as_change():
    assert h3.angle_deg([0, 0, 0], [1500, 0, 0]) == 180.0 and h3.angle_deg([0, 0, 0], [0, 0, 0]) == 0.0
    assert h3.angle_deg([1, 0, 0], [0, 1, 0]) == pytest.approx(90.0)


def test_episode_head_is_first_correction_after_good():
    judge = pd.DataFrame({"client_ts": list("abcdefg"), "result": ["good", "correction_decided", "skipped_delay_bounds", "correction_decided",
                                                                  "good", "skipped_delay_bounds", "correction_decided"]})
    assert h3.episode_heads(judge)["client_ts"].tolist() == ["b", "g"]


def test_link_finds_previous_loss_inside_window():
    table = rpcs([False, True, False, False, False, False])
    events = h3.loss_events(table, 5.0)
    heads = pd.DataFrame({"client_ts": ["2", "5", "0"]})
    links = h3.link_heads(heads, table, events, window=1)
    assert links["distance"].tolist() == [1, 4, -1] and links["event"].tolist() == [0, -1, -1]
    assert h3.link_heads(heads, table, events, window=6)["event"].tolist() == [0, 0, -1]


def test_concentration_and_fisher():
    events = pd.DataFrame({"changed_direct": [True] * 9 + [False] * 77})
    counts = h3.concentration(events, set(range(8)) | set(range(9, 15)), "changed_direct")
    assert counts == {"linked_changed": 8, "linked_other": 6, "unlinked_changed": 1, "unlinked_other": 71}
    assert h3.fisher_p(counts) < 1e-5


def test_base_rate_counts_pairs():
    table = rpcs([False] * 5, accel_x=[1, 1, -1, -1, -1], important=[0, 1, 1, 0, 1])
    rates = h3.base_rates(table, 5.0)
    assert rates["direct"] == pytest.approx(1 / 4) and rates["ack"] == pytest.approx(2 / 4)


def test_send_gaps_use_since_adj_and_frame_difference():
    sent = pd.DataFrame({"frame": [10, 17, 23], "since_adj_s": [5.0, 0.1167, 0.1001]})
    gaps = h4.send_gaps(sent)
    assert gaps["frames"].tolist() == [7, 6] and gaps["seconds"].tolist() == [0.1167, 0.1001]


def test_arrival_pairs_by_target_stamp():
    sent = pd.DataFrame({"pending_ts": ["1", "2"], "qpc_s": [10.0, 20.0], "frame": [5, 9]})
    judge = pd.DataFrame({"client_ts": ["1", "2"], "qpc_s": [9.99, 19.99], "frame": [5, 9]})
    adjust = pd.DataFrame({"target_ts": ["1"], "qpc_s": [10.05]})
    out = h4.arrival(sent, judge, adjust)
    assert len(out) == 1 and out["recv_qpc"].iloc[0] - out["decide_qpc"].iloc[0] == pytest.approx(0.06)


def test_onsets_find_zero_to_nonzero():
    moves = pd.DataFrame({"accel_x": [0.0, 0.0, 1.0, 1.0, 0.0, 1.0], "accel_y": [0.0] * 6})
    assert block_e.onsets(moves).index.tolist() == [2, 5]


class PoseRun:
    args = {"client_fps": 60}

    def __init__(self, tables):
        self.tables = tables

    def table(self, name):
        return self.tables.get(name)

    def trial_frames(self, role):
        return {1, 2, 3, 4}


def test_block_e_reads_cli_pose_without_cli_send_for_the_baseline_pawn():
    played = pd.DataFrame({"qpc_s": [1.0, 2.0, 3.0], "frame": [1, 2, 3], "move_fwd": [0.0, 1.0, 1.0], "move_right": [0.0, 0.0, 0.0]})
    pose = pd.DataFrame({"qpc_s": [1.0, 2.0, 2.1, 2.2], "loc_x": [0.0, 0.0, 0.5, 2.0], "loc_y": [0.0, 0.0, 0.0, 0.0]})
    row = block_e.metrics(PoseRun({"client_cli_input": played, "client_cli_pose": pose}), {"motion_threshold_cm": 1.0, "motion_threshold_low_cm": 0.1})
    assert row["reaction_onsets"] == 1
    assert row["reaction_ms"] == pytest.approx(200) and row["reaction_low_ms"] == pytest.approx(100)


def test_fits_is_empty_when_no_run_has_replays():
    frame = pd.DataFrame({"inject_mode": ["None"], "set_rtt_ms": [100], "rtt_ms": [135.0]})
    assert tables.fits(frame, 3).empty


def test_criteria_load_accepts_runs_without_corrections(tmp_path):
    path = tmp_path / "c.yaml"
    item = {"id": "X", "hypothesis": "H2", "text": "t", "metric": "post_error_last_cm_max", "op": "<=", "value": 1}
    path.write_text(yaml.safe_dump({"criteria": [item]}), encoding="utf-8")
    assert criteria.load(path, pd.DataFrame({"below_mpes_corrections": [0], "corr_sent": [0]}))
    with pytest.raises(SystemExit):
        criteria.load(path, pd.DataFrame({"replay_mean": [1.0]}))


def test_block_e_is_empty_without_position_tables():
    assert block_e.metrics(PoseRun({}), {"motion_threshold_cm": 1.0, "motion_threshold_low_cm": 0.1}) == {}


def test_block_e_reaction_is_the_median_of_onsets():
    """docs/criteria.yaml metrics.reaction_ms는 중앙값이다. 평균은 reaction_mean_ms로 남는다(S11-fix)."""
    played = pd.DataFrame({"qpc_s": [0.5, 1.0, 2.0, 3.0, 4.0, 5.0], "frame": [1, 2, 2, 3, 3, 4],
                           "move_fwd": [0.0, 1.0, 0.0, 1.0, 0.0, 1.0], "move_right": [0.0] * 6})
    pose = pd.DataFrame({"qpc_s": [0.9, 1.1, 2.9, 3.2, 4.9, 5.6], "loc_x": [0.0, 2.0, 2.0, 4.0, 4.0, 6.0], "loc_y": [0.0] * 6})
    row = block_e.metrics(PoseRun({"client_cli_input": played, "client_cli_pose": pose}), {"motion_threshold_cm": 1.0, "motion_threshold_low_cm": 0.1})
    assert row["reaction_onsets"] == 3 and row["reaction_missing"] == 0
    assert row["reaction_ms"] == pytest.approx(200) and row["reaction_mean_ms"] == pytest.approx(300)  # 0.1, 0.2, 0.6초
    assert row["reaction_frames"] == pytest.approx(12)


def test_reaction_latency_threshold_and_xy_only():
    positions = pd.DataFrame({"qpc_s": [0.0, 1.0, 2.0, 3.0], "x": [0.0, 0.0, 0.05, 0.5], "y": [0.0] * 4})
    assert block_e.reaction_latency(positions, [1.0], 0.1) == [2.0]
    assert block_e.reaction_latency(positions, [1.0], 0.01) == [1.0]
    assert math.isnan(block_e.reaction_latency(positions, [1.0], 5.0)[0])


@pytest.mark.parametrize("during, expected", [([["UnrealEditor.exe", "client"]], 0.0), ([["Code.exe", "other"], ["Discord.exe", "other"]], 1.0)])
def test_left_ratio_is_exact_when_only_one_role(during, expected):
    assert common.left_ratio({"during": during}) == expected


def test_left_ratio_is_unknown_when_roles_mix_without_samples():
    assert math.isnan(common.left_ratio({"during": [["Code.exe", "other"], ["UnrealEditor.exe", "client"]]}))
    assert math.isnan(common.left_ratio({}))


def test_left_ratio_uses_sample_counts_when_saved():
    assert common.left_ratio({"during": [["Code.exe", "other"], ["UnrealEditor.exe", "client"]], "samples": 4, "client_samples": 3}) == 0.25


def test_input_onsets_use_replay_table():
    played = pd.DataFrame({"move_fwd": [0.0, 1.0, 1.0, 0.0, 0.0], "move_right": [0.0, 0.0, 0.0, 0.0, 1.0]})
    assert block_e.input_onsets(played).index.tolist() == [1, 4]


def test_inject_to_correction_starts_after_the_injection_frame():
    inject = pd.DataFrame({"frame": [10, 20], "qpc_s": [1.0, 2.0]})
    judge = pd.DataFrame({"frame": [10, 12, 13, 25], "qpc_s": [0.99, 1.05, 1.07, 2.1],
                          "result": ["correction_decided", "correction_decided", "correction_decided", "good"]})
    values = h1.inject_to_correction(inject, judge)
    assert values[0] == pytest.approx(0.05) and math.isnan(values[1])


class FakeRun:
    id = "x"
    instrumented = True

    def __init__(self, manifest):
        self.manifest, self.args = manifest, manifest["args"]

    def info(self, role):
        return {"mpes_cm2": "3", "adj_interval_s": "0.100000001"}


ARGS = {"rtt_ms": 100, "loss_pct": 0, "host_fps": 60, "client_fps": 60}


def test_condition_reads_s4_values():
    manifest = {"kind": "measure", "args": ARGS | {"inject_mode": "Pulse", "inject_delta": -30},
                "input_file": {"path": "Inputs/rotate_120.csv", "meta": ["cmclab_input v1", "pattern=rotate"]}}
    row = conditions.condition(FakeRun(manifest))
    assert (row["inject_mode"], row["pattern"], row["input_file"]) == ("Pulse", "rotate", "rotate_120")
    key = conditions.condition_key(row)
    assert "inject_delta=-30" in key and "input_file=rotate_120" in key


def test_condition_key_prefers_condition_id_and_s3_runs_have_defaults():
    plain = conditions.condition(FakeRun({"kind": "check", "args": ARGS | {"extra_client_args": ["-CmcLab.TestInputPeriodSeconds=0.2"]}}))
    assert (plain["inject_mode"], plain["pattern"]) == ("None", "test_input")
    named = conditions.condition(FakeRun({"kind": "measure", "condition_id": "B_rtt100", "args": ARGS}))
    assert conditions.condition_key(named) == "B_rtt100"


def synthetic_runs():
    """블록 A~E의 모든 그림이 그려지는 per_run 표. 재실행 수는 왕복 지연에 비례한다."""
    rows = []
    for rtt, loss, fps, pattern, mpes, adj in [(0, 0, 60, "straight", 3.0, 0.1), (50, 2, 60, "straight", 3.0, 0.05), (100, 5, 60, "straight", 3.0, 0.2),
                                               (200, 0, 30, "turn", 0.25, 0.1), (400, 2, 30, "turn", 25.0, 0.1)]:
        for repeat in range(2):
            actual = rtt + 36 + repeat
            rows.append({"run_id": f"r{rtt}_{repeat}", "kind": "measure", "block": "A,B,C,D,E", "condition_id": None, "inject_mode": "Pulse", "pattern": pattern,
                         "predict": "cmc", "set_rtt_ms": rtt, "set_loss_pct": loss, "set_host_fps": fps, "mpes_cm2": mpes, "adj_interval_s": adj, "rtt_ms": actual,
                         "replay_mean": actual * 0.06 + 2, "replay_mean_all": actual * 0.06 + 2, "gap_s_mean": adj + 0.017, "rpc_loss_pct": loss,
                         "corr_sent_per_min": loss * 2.0 + repeat, "rpcs": 1000, "gap_frames_hist": '{"6": 10, "7": 20}' if fps == 60 else '{"3": 12, "4": 18}',
                         "reaction_ms": 0.0, "condition": f"c{rtt}", "post_error_last_cm_max": 0.5, "below_mpes_corrections": 0, "corr_dropped": 5,
                         "trip_excess_ms": 1000 / fps * 0.5 + repeat, "capsule_radius_cm": 35.0, "rtt_high": bool(repeat)})
    return pd.DataFrame(rows)


def synthetic_pulses(frame):
    """회차마다 펄스 4개. 넷째는 재실행 이동 0개라 빈 값이다."""
    return pd.DataFrame([{"run_id": name, "episode": e, "pulse": e, "post_error_cm": 0.0 if e < 4 else math.nan, "replay_count": 6 if e < 4 else 0}
                         for name in frame["run_id"] for e in (1, 2, 3, 4)])


def test_figures_draw_all_blocks(tmp_path):
    frame = synthetic_runs()
    fit = tables.fits(frame, 3)
    assert fit["r2"].iloc[0] == pytest.approx(1.0)
    drawn = figures.draw_all(frame, fit, tmp_path, synthetic_pulses(frame))
    assert all(drawn.values())
    for name in ("A_interval", "B_replay", "B_post_error_last", "C_loss", "D_frames", "D_trip_excess", "E_reaction"):
        assert (tmp_path / f"{name}.png").stat().st_size > 0 and (tmp_path / f"{name}.svg").stat().st_size > 0


def test_high_cluster_mark_reads_csv_text():
    """per_run.csv를 다시 읽으면 rtt_high가 문자열이나 빈 값일 수 있다."""
    frame = pd.DataFrame({"rtt_high": [True, "True", "False", np.nan, 1]})
    assert figures._high(frame).tolist() == [True, True, False, False, True]
    assert not figures._high(pd.DataFrame({"x": [1]})).any()


def test_figures_are_16cm_wide(tmp_path):
    frame = synthetic_runs()
    figures.draw_all(frame, tables.fits(frame, 3), tmp_path)
    assert image.imread(tmp_path / "D_frames.png").shape[1] == pytest.approx(16 / 2.54 * figures.DPI, abs=1)
    assert image.imread(tmp_path / "A_interval.png").shape[1] == pytest.approx(16 / 2.54 * figures.DPI, abs=1)


def test_gaps_past_last_bin_fold_into_it():
    assert figures._pooled_hist(pd.DataFrame({"gap_frames_hist": ['{"7": 2, "16": 1, "40": 3}']}), 16) == {7: 2, 16: 4}


def test_figures_skip_when_no_data(tmp_path):
    drawn = figures.draw_all(pd.DataFrame({"run_id": ["a"], "set_rtt_ms": [100]}), pd.DataFrame(columns=["inject_mode", "r2"]), tmp_path)
    assert not any(drawn.values())


def test_fit_is_withheld_with_too_few_levels():
    frame = pd.DataFrame({"inject_mode": ["none"] * 3, "set_rtt_ms": [100] * 3, "rtt_ms": [135.0, 137.0, 150.0], "replay_mean": [8.0, 8.0, 9.0]})
    fit = tables.fits(frame, 3)
    assert pd.isna(fit["r2"].iloc[0]) and "맞추지 않음" in fit["note"].iloc[0]


def criterion(**kwargs):
    return {"id": "x", "hypothesis": "H", "text": "t", "op": "<=", "value": 1.0} | kwargs


def test_criteria_pass_fail_and_no_data():
    frame = synthetic_runs()
    assert criteria.evaluate(frame, criterion(metric="below_mpes_corrections", agg="sum"), False)["status"] == "통과"
    assert criteria.evaluate(frame, criterion(metric="corr_dropped", agg="sum"), False)["status"] == "불통과"
    assert criteria.evaluate(frame, criterion(metric="corr_dropped", where={"block": "Z"}), False)["status"] == "자료 없음"


def test_criteria_compare_and_ignore_block():
    frame = synthetic_runs()
    item = criterion(metric="corr_sent_per_min", where={"block": "Z", "set_loss_pct": 5}, compare={"block": "Z", "set_loss_pct": 0}, op=">", value=0)
    assert criteria.evaluate(frame, item, False)["status"] == "자료 없음"
    result = criteria.evaluate(frame, item, True)
    assert result["status"] == "통과" and result["value"] == pytest.approx(10.0)


def test_criteria_gap_share_and_fit():
    frame = synthetic_runs()
    share = criteria.evaluate(frame, criterion(metric="gap_frames_share", frames=[6, 7], where={"set_host_fps": 60}, op=">=", value=0.9), False)
    assert share["value"] == pytest.approx(1.0) and share["status"] == "통과"
    assert criteria.evaluate(frame, criterion(metric="replay_fit_r2", op=">=", value=0.95), False)["status"] == "통과"


def test_criteria_reject_unknown_metric(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text(yaml.safe_dump({"criteria": [criterion(metric="오타")]}, allow_unicode=True), encoding="utf-8")
    with pytest.raises(SystemExit):
        criteria.load(path, synthetic_runs())


CRITERIA_FILE = criteria.Path(__file__).resolve().parent.parent.parent / "docs" / "criteria.yaml"
PARAMS_FILE = criteria.Path(__file__).resolve().parent.parent / "params.yaml"


def test_criteria_file_is_final_and_matches_params():
    document = criteria.load_document(CRITERIA_FILE, pd.DataFrame(), yaml.safe_load(PARAMS_FILE.read_text(encoding="utf-8")))
    items = document["criteria"]
    assert document["status"] == "final" and not any(item.get("placeholder") for item in items)
    assert {item["hypothesis"] for item in items} == {"H1", "H2", "H3", "H4"}
    assert all(item["op"] in criteria.OPS for item in items)
    assert len({item["id"] for item in items}) == len(items)


def test_criteria_metrics_are_all_defined_in_the_file():
    document = yaml.safe_load(CRITERIA_FILE.read_text(encoding="utf-8"))
    assert {item["metric"] for item in document["criteria"]} <= set(document["metrics"])


def test_definitions_must_match_the_params_actually_used(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text(yaml.safe_dump({"definitions": {"link_window_wide_rpcs": 6}, "criteria": []}), encoding="utf-8")
    assert criteria.load_document(path, pd.DataFrame(), {"link_window_wide_rpcs": 6})
    with pytest.raises(SystemExit):
        criteria.load_document(path, pd.DataFrame(), {"link_window_wide_rpcs": 1})


def test_each_condition_takes_the_worst_condition():
    frame = pd.DataFrame({"condition_id": ["a", "a", "b", "b"], "block": ["A"] * 4, "corr_dropped": [5, 5, 0, 0]})
    item = criterion(metric="corr_dropped", agg="sum", each_condition="min", where={"block": "A"}, op=">", value=0)
    assert criteria.evaluate(frame, item, False)["status"] == "불통과"
    frame.loc[3, "corr_dropped"] = 1
    result = criteria.evaluate(frame, item, False)
    assert result["status"] == "통과" and result["value"] == 1


def test_drop_conditions_removes_whole_condition_and_says_so():
    frame = pd.DataFrame({"condition_id": ["big", "big", "ok"], "gap_le_threshold": [9, 0, 0], "corr_large": [3, 0, 0]})
    item = criterion(metric="gap_le_threshold", agg="sum", drop_conditions_if={"metric": "corr_large", "op": ">", "value": 0}, op="==", value=0)
    result = criteria.evaluate(frame, item, False)
    assert result["status"] == "통과" and "뺀 조건 1" in result["basis"] and "1회차" in result["basis"]


def test_drop_conditions_leaving_nothing_is_no_data():
    frame = pd.DataFrame({"condition_id": ["big"], "gap_le_threshold": [0], "corr_large": [3]})
    item = criterion(metric="gap_le_threshold", agg="sum", drop_conditions_if={"metric": "corr_large", "op": ">", "value": 0}, op="==", value=0)
    assert criteria.evaluate(frame, item, False)["status"] == "자료 없음"


def test_gap_below_counts_shorter_gaps_and_needs_gaps():
    frame = pd.DataFrame({"gap_frames_hist": ['{"4": 2, "5": 7}', '{"6": 1}', None]})
    assert criteria._gap_below(frame, {"frames_below": 5})[0] == 2
    assert criteria._gap_below(frame, {"frames_below": 4})[0] == 0
    assert math.isnan(criteria._gap_below(frame.iloc[2:], {"frames_below": 5})[0])


def test_skip_share_pools_runs_and_needs_cases():
    frame = pd.DataFrame({"skipped_after_correction": [3.0, 1.0, np.nan], "judged_after_correction": [0.0, 1.0, np.nan]})
    assert criteria._skip_share(frame, {})[0] == pytest.approx(0.8)
    assert math.isnan(criteria._skip_share(frame.iloc[2:], {})[0])
    assert math.isnan(criteria._skip_share(pd.DataFrame({"skipped_after_correction": [0.0], "judged_after_correction": [0.0]}), {})[0])


def test_rerun_rules_do_not_flag_every_30fps_run():
    """호스트 30 fps는 모든 프레임이 33 ms라 25 ms 초과가 프레임 수와 같다. 등록한 규칙에서 그 값으로 걸리면 안 된다."""
    rules = yaml.safe_load(CRITERIA_FILE.read_text(encoding="utf-8"))["rerun_rules"]
    frame = pd.DataFrame({"run_id": ["h30", "h30_bad", "h45_bad", "h60", "h60_bad", "left"], "set_host_fps": [30, 30, 45, 60, 60, 60],
                          "host_over_25ms": [1799, 1799, 4, 3, 4, 0], "host_over_50ms": [0, 4, 0, 0, 0, 0], "fg_left_ratio": [0.0, 0.0, 0.0, 0.1, 0.0, 0.2]})
    assert sorted(name for name, _ in criteria.rerun_rows(frame, rules)) == ["h30_bad", "h45_bad", "h60_bad", "left"]


def test_markdown_marks_prelim_values_as_not_judged(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text(yaml.safe_dump({"criteria": [criterion(metric="below_mpes_corrections", agg="sum")]}, allow_unicode=True), encoding="utf-8")
    assert "판정 아님" in criteria.markdown(synthetic_runs(), path, False, "n", judging=False)
    assert "판정 아님" not in criteria.markdown(synthetic_runs(), path, False, "n")


def test_after_correction_by_kind_splits_the_bypass_total():
    """H1 ④를 그 프레임의 첫 보정 종류로 나눈다(S11 승인 3). 합은 s3_crosscheck.bypass_row의 두 칸과 같다."""
    judge = pd.DataFrame({"frame": [1, 1, 1, 2, 2, 3, 3, 3, 4], "result": ["good", "correction_decided", "skipped_delay_bounds", "forced", "skipped_delay_bounds",
                                                                           "force_client_update", "good", "skipped_delay_bounds", "good"]})
    out = h1.after_correction_by_kind(judge)
    assert (out["skipped_after_decided"], out["judged_after_decided"]) == (1, 0)
    assert (out["skipped_after_forced"], out["judged_after_forced"]) == (1, 0)
    assert (out["skipped_after_force_update"], out["judged_after_force_update"]) == (1, 1)


def test_rtt_high_uses_the_s8_rule():
    from s8_tables import CLUSTER_GAP_MS
    assert common.CLUSTER_GAP_MS == CLUSTER_GAP_MS
    frame = pd.DataFrame({"set_rtt_ms": [100, 100, 100, 200, 200], "set_host_fps": [60, 60, 45, 60, 60], "rtt_ms": [136.0, 152.0, 141.0, 236.0, 244.0]})
    assert tables.rtt_high(frame).tolist() == [False, True, False, False, False]  # 244 − 236 = 8은 8 넘게가 아니다


class SendRun:
    """pulse_rows 시험용. 시행 구간 = 표 전체."""
    id, instrumented = "b", True

    def __init__(self, tables):
        self.tables = tables

    def trial(self, name):
        return self.tables.get(name)

    def table(self, name):
        return self.tables.get(name)

    def info(self, role):
        return {"adj_interval_s": "0.1"}


def test_pulse_rows_agree_with_episode_last(monkeypatch):
    sent = pd.DataFrame({"result": ["corr_sent"] * 5, "qpc_s": [5.1, 5.2, 5.3, 10.1, 10.2], "pending_ts": ["1", "2", "3", "4", "5"], "frame": [1, 7, 13, 301, 307]})
    replay = pd.DataFrame({"target_ts": ["1", "2", "3", "4", "5"], "replay_count": [6, 6, 6, 6, 0], "post_error_cm": [3.0, 2.0, 0.5, 4.0, math.nan],
                           "post_error_status": ["ok", "ok", "ok", "ok", "no_replay"]})
    inject = pd.DataFrame({"action": ["on", "off", "on", "off"], "pulse_index": [1, 1, 2, 2], "qpc_s": [5.0, 5.5, 10.0, 10.5]})
    monkeypatch.setattr(h2, "replay_table", lambda run: replay)
    rows = h2.pulse_rows(SendRun({"host_srv_send": sent, "host_srv_inject": inject}), 100.0, {"episode_gap_intervals": 2})
    assert [(r["episode"], r["pulse"], r["corrections"], r["pending_ts"]) for r in rows] == [(1, 1, 3, "3"), (2, 2, 2, "5")]
    assert rows[0]["post_error_cm"] == 0.5 and math.isnan(rows[1]["post_error_cm"])
    last = h2._episode_last(replay, sent, 0.1 + 2 * 0.1)
    assert (last["post_error_last_n"], last["post_error_last_missing"], last["post_error_last_cm_max"]) == (2, 1, 0.5)


def test_judgment_row_keeps_evaluate_and_counts_events():
    frame = pd.DataFrame({"run_id": ["a1", "a2", "b1"], "condition_id": ["A1", "A1", "B1"], "block": ["A", "A,D", "B"],
                          "corr_dropped": [3, 0, 5], "corr_decided": [10, 4, 6], "corr_large": [0, 0, 1], "gap_le_threshold": [0, 0, 2], "corr_sent": [7, 4, 1]})
    drop = {"id": "H1-2", "hypothesis": "H1", "text": "t", "metric": "gap_le_threshold", "agg": "sum", "where": {},
            "drop_conditions_if": {"metric": "corr_large", "op": ">", "value": 0}, "op": "==", "value": 0}
    least = {"id": "H1-3", "hypothesis": "H1", "text": "t", "metric": "corr_dropped", "agg": "sum", "each_condition": "min", "where": {"block": "A"}, "op": ">", "value": 0}
    for item, runs, events in ((drop, 2, 11), (least, 2, 3)):
        row, base = criteria.judgment_row(frame, item, False), criteria.evaluate(frame, item, False)
        assert (row["value"], row["status"], row["basis"]) == (base["value"], base["status"], base["basis"])
        assert (row["n_runs"], row["n_events"]) == (runs, events)
    assert "B1" in criteria.judgment_row(frame, drop, False)["note"]


def judged_frame():
    """등록 20항목의 지표 열을 모두 갖춘 가짜 per_run 표(값이 없는 항목은 자료 없음으로 남는다)."""
    cells = {f"{name}_{key}": 1 for name in ("direct", "ack") for key in ("linked_changed", "linked_other", "unlinked_changed", "unlinked_other")}
    kinds = {f"{verb}_after_{name}": 0 for name in ("decided", "forced", "force_update") for verb in ("skipped", "judged")}
    return synthetic_runs().assign(good_above_mpes=0, gap_le_threshold=0, corr_decided=10, corr_forced=0, corr_force_update=0, corr_large=0, corr_sent=6,
                                   judge_good=50, judge_rows=60, skipped_after_correction=4, judged_after_correction=0, replays=20, post_error_last_n=4,
                                   trip_pairs=30, input_file=["straight", "rotate_240", "irregular_s1"] * 3 + ["straight"], loss_events=20, loss_linked_wide=5,
                                   loss_linked_wide_changing=4, speed_frames=3000, speed_frames_changing=700, base_rate_direct=0.1, base_rate_ack=0.1,
                                   **cells, **kinds)


def test_judgment_table_matches_evaluate_on_every_registered_item():
    """등록 파일 전체로 판정표와 criteria_check.md(evaluate)가 같은 값과 상태를 낸다."""
    frame = judged_frame()
    document = criteria.load_document(CRITERIA_FILE, frame)
    table = criteria.judgment_table(frame, CRITERIA_FILE, False)
    assert len(table) == 20
    for item, row in zip(document["criteria"], table.to_dict("records")):
        base = criteria.evaluate(frame, item, False)
        assert row["status"] == base["status"] and (row["value"] == base["value"] or (math.isnan(row["value"]) and math.isnan(base["value"])))


def test_judgment_notes_spell_out_kinds_and_fisher_cells():
    """H1-4 주석은 보정 종류별 수와 근거 줄(S11 승인 3), H3-3은 Fisher 2×2 네 칸(승인 5)을 적는다."""
    frame = judged_frame().assign(corr_forced=1, skipped_after_decided=3, skipped_after_forced=1)
    table = criteria.judgment_table(frame, CRITERIA_FILE, False).set_index("id")
    assert "10144" in table.loc["H1-4", "note"] and "10196" in table.loc["H1-4", "note"]
    parts = json.loads(table.loc["H1-4", "detail"])
    assert parts["forced"]["decided"] == 10 and parts["correction_decided"]["skipped"] == 30 and parts["forced"]["skipped"] == 10
    assert json.loads(table.loc["H3-3b", "detail"]) == {"a": 4, "b": 1, "c": 696, "d": 2299}  # 불규칙 5%는 한 행
    assert "rotate_240" in table.loc["H3-2a", "note"] and "straight" in table.loc["H3-2a", "note"]


def test_hypothesis_needs_every_item_to_pass():
    table = pd.DataFrame({"judging": [True] * 4, "hypothesis": ["H1", "H1", "H2", "H3"], "id": ["a", "b", "c", "d"], "status": ["통과", "통과", "자료 없음", "불통과"]})
    summary = criteria.hypothesis_summary(table).set_index("hypothesis")
    assert summary.loc["H1", "verdict"] == "맞음"
    assert summary.loc["H2", "verdict"] == "틀림" and summary.loc["H2", "not_passed"] == "c(자료 없음)"
    assert summary.loc["H3", "verdict"] == "틀림"
    assert criteria.hypothesis_summary(table.assign(judging=False)).set_index("hypothesis").loc["H1", "verdict"] == "기준과 모두 맞음(판정 아님)"


class FrameRun:
    args = {"host_fps": 60}

    def __init__(self, tables, trial_frames=None):
        self.tables, self.frames = tables, trial_frames

    def trial(self, name):
        return self.tables[name]

    def table(self, name):
        return self.tables.get(name)

    def trial_frames(self, role):
        return self.frames


@pytest.mark.parametrize("offset_ms, phase_ms, to_zero_ms", [(5.0, 5.0, 5.0), (16.0, 16.0, 2 / 3)])
def test_phase_is_circular_mean_inside_host_frame(offset_ms, phase_ms, to_zero_ms):
    host = np.arange(600) / 60
    run = FrameRun({"host_frame": pd.DataFrame({"qpc_s": host}), "client_frame": pd.DataFrame({"qpc_s": host + offset_ms / 1e3})})
    out = common.phase(run)
    assert out["phase_ms"] == pytest.approx(phase_ms, abs=1e-6) and out["phase_to_zero_ms"] == pytest.approx(to_zero_ms, abs=1e-6)
    assert out["phase_conc"] == pytest.approx(1.0) and out["phase_first_ms"] == pytest.approx(phase_ms, abs=1e-6)


def test_phase_concentration_falls_when_phase_moves():
    host = np.arange(600) / 60
    run = FrameRun({"host_frame": pd.DataFrame({"qpc_s": host}), "client_frame": pd.DataFrame({"qpc_s": host + np.linspace(0, 1 / 60, 600, endpoint=False)})})
    assert common.phase(run)["phase_conc"] < 0.1


def test_velocity_step_is_change_to_next_frame():
    pose = pd.DataFrame({"frame": [10, 11, 12, 13], "vel_x": [600.0, 600.0, 603.0, 603.0], "vel_y": [0.0, 0.0, 4.0, 4.0]})
    steps = h3.velocity_steps(pose)
    assert steps.loc[10] == 0 and steps.loc[11] == pytest.approx(5.0) and steps.loc[12] == 0 and math.isnan(steps.loc[13])


def test_velocity_changing_reads_first_move_of_each_event():
    steps = pd.Series([0.0, 5.0, 0.0, 5.0], index=[10, 11, 12, 13])
    rpcs = pd.DataFrame({"frame": [10, 11, 12, 13]})
    events = pd.DataFrame({"start": [0, 1, 3]})
    assert h3.velocity_changing(rpcs, events, steps, 1.0).tolist() == [False, True, True]
    assert h3.velocity_changing(rpcs, events.iloc[:0], steps, 1.0).tolist() == []


def test_speed_metrics_counts_each_loss_event_once_and_trial_frames_only():
    pose = pd.DataFrame({"frame": [1, 2, 3, 4, 5, 6], "vel_x": [0.0, 0.0, 50.0, 50.0, 100.0, 100.0], "vel_y": [0.0] * 6})
    run = FrameRun({"client_cli_pose": pose}, {3, 4, 5, 6})
    rpcs = pd.DataFrame({"frame": [1, 2, 3, 4, 5, 6]})
    events = pd.DataFrame({"start": [1, 2, 4]})
    wide = pd.DataFrame({"event": [0, 0, 2, -1]})
    out = h3.speed_metrics(run, rpcs, events, wide, 1.0)
    assert out["loss_linked_wide"] == 2 and out["loss_linked_wide_changing"] == 1
    assert out["loss_events_changing"] == 1
    assert out["speed_frames"] == 3 and out["speed_frames_changing"] == 1  # 프레임 3~5. 6은 다음 프레임이 없다


def test_speed_metrics_is_empty_without_pose_table():
    assert h3.speed_metrics(FrameRun({}), pd.DataFrame(), pd.DataFrame(), pd.DataFrame({"event": []}), 1.0) == {}


def test_speed_pooled_sums_runs_and_keeps_fisher_rows_apart():
    frame = pd.DataFrame({"loss_linked_wide": [5, 3], "loss_linked_wide_changing": [5, 3], "loss_events": [90, 110], "speed_frames": [500, 500], "speed_frames_changing": [110, 110]})
    out = h3.speed_pooled(frame)
    assert out["h3_link_ratio"] == pytest.approx(0.04) and out["h3_speed_linked"] == 8
    assert out["h3_speed_share"] == 1 and out["h3_speed_frames_share"] == pytest.approx(0.22) and out["h3_speed_excess"] == pytest.approx(0.78)
    expected = h3.stats.fisher_exact([[8, 0], [212, 780]], alternative="greater")[1]
    assert out["h3_speed_fisher_p"] == pytest.approx(expected) and out["h3_speed_fisher_p"] < 0.05


def test_speed_pooled_without_links_has_no_share_but_keeps_ratio():
    frame = pd.DataFrame({"loss_linked_wide": [0], "loss_linked_wide_changing": [0], "loss_events": [178], "speed_frames": [3600], "speed_frames_changing": [36]})
    out = h3.speed_pooled(frame)
    assert out["h3_link_ratio"] == 0 and math.isnan(out["h3_speed_share"]) and math.isnan(out["h3_speed_fisher_p"])


def test_trip_time_uses_first_send_of_the_target_move():
    sent = pd.DataFrame({"pending_ts": ["1", "2", "3"]})
    moves = pd.DataFrame({"ts": ["1", "1", "2", "3"], "qpc_s": [10.0, 10.5, 11.0, 12.0]})  # 뒤의 "1"은 Old 재전송이다
    adjust = pd.DataFrame({"target_ts": ["1", "2", "2"], "qpc_s": [10.2, 11.3, 11.9]})
    out = h4.trip_times(sent, moves, adjust)
    assert out.tolist() == pytest.approx([200.0, 300.0])  # "3"은 수신이 없어 빠진다


def test_trip_excess_subtracts_run_rtt_and_counts_host_frames():
    sent = pd.DataFrame({"pending_ts": ["1", "2"]})
    run = FrameRun({"client_cli_send": pd.DataFrame({"ts": ["1", "2"], "qpc_s": [10.0, 11.0]}), "client_cli_adjust": pd.DataFrame({"target_ts": ["1", "2"], "qpc_s": [10.15, 11.17]})})
    out = h4.trip_metrics(run, sent, 140.0)
    assert out["trip_pairs"] == 2 and out["trip_mean_ms"] == pytest.approx(160.0)
    assert out["trip_excess_ms"] == pytest.approx(20.0) and out["trip_excess_frames"] == pytest.approx(1.2)


def test_per_condition_mean_std_n():
    frame = synthetic_runs().assign(condition="c")
    frame["pattern"] = "straight"
    out = tables.per_condition(frame.drop(columns=["rpcs"]))
    assert out["n_runs"].iloc[0] == 10
    assert out["rtt_ms_mean"].iloc[0] == pytest.approx(frame["rtt_ms"].mean())
    assert out["rtt_ms_std"].iloc[0] == pytest.approx(np.std(frame["rtt_ms"], ddof=1))


def test_episode_last_ends_at_each_long_gap():
    # 펄스 둘: 짧은 간격으로 이어지다 긴 공백. 왕복보다 긴 묶음도 끝 보정 하나만 나온다.
    assert h2.episode_last_indices([0.0, 0.117, 0.234, 0.351, 5.0, 5.117], 0.34) == [3, 5]
    assert h2.episode_last_indices([], 0.34) == []


def test_replay_y_counts_empty_replays_when_available():
    assert h2.with_replay_y(pd.DataFrame({"replay_mean": [1.0], "replay_mean_all": [0.25]}))["replay_y"].iloc[0] == 0.25
    assert h2.with_replay_y(pd.DataFrame({"replay_mean": [1.0]}))["replay_y"].iloc[0] == 1.0


def test_in_block_uses_tags_and_keeps_untagged_tables():
    frame = pd.DataFrame({"block": ["A,B,D", "C", None]})
    assert len(conditions.in_block(frame, "B")) == 1
    assert len(conditions.in_block(pd.DataFrame({"block": [None, None]}), "B")) == 2


def test_fits_uses_block_b_only():
    frame = pd.DataFrame({"block": ["B", "B", "B", "D"], "inject_mode": ["Sustained"] * 4, "set_rtt_ms": [0, 100, 200, 200], "rtt_ms": [0.0, 100.0, 200.0, 200.0],
                          "replay_mean": [1.0, 7.0, 13.0, 99.0]})
    row = tables.fits(frame, 3).iloc[0]
    assert row["n"] == 3 and row["r2"] == pytest.approx(1.0)
