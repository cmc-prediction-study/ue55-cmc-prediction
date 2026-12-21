"""조건 실행기: 전개, 겹침, 순서, 다시 측정(순서 끝에 다시 넣기, 상한, 멈춤), 재개, 시험 실행. run_pair는 가짜로 바꾼다."""
import csv
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import run_conditions as rc  # noqa: E402

from analysis import conditions, criteria, load  # noqa: E402

SUSTAINED = {"inject_mode": "Sustained", "inject_delta": -30, "inject_start": 5}


def plan(name, **overrides):
    doc, decisions, _ = rc.load_set(name)
    return doc, rc.expand(doc, decisions | overrides)


def test_prelim_has_59_runs_with_the_requested_groups():
    doc, items = plan("prelim")
    runs = rc.build_plan(items, "p", 1, doc["shuffle"], None)
    counts = {}
    for run in runs:
        counts[run.condition.groups[0]] = counts.get(run.condition.groups[0], 0) + 1
    assert len(runs) == 59
    assert counts == {"E": 10, "load": 3, "A_inj": 3, "A": 9, "B": 10, "C": 9, "C_rot": 2, "D": 8, "R": 5}


@pytest.mark.parametrize("overrides, count", [({}, 38), ({"input_block_e": "Inputs/straight.csv"}, 37), ({"inject_b": SUSTAINED}, 36),
                                              ({"inject_b": SUSTAINED, "input_block_e": "Inputs/straight.csv"}, 35)])
def test_main_condition_count_follows_decisions(overrides, count):
    assert len(plan("main", **overrides)[1]) == count


def test_main_is_the_registered_plan():
    """사전 등록(prereg-v1)의 값이다. 190회차, 겹침 하나."""
    doc, items = plan("main")
    assert len(rc.build_plan(items, "m", 1, doc["shuffle"], None)) == doc["expected_runs"] == 190
    assert {item.id: (item.blocks, item.aliases) for item in items if item.aliases} == {"A_mbase_a01": (["A", "D"], ["D_h60_rtt100"])}
    by_id = {item.id: item.fields for item in items}
    assert by_id["B_rtt400"]["inject_mode"] == "Pulse" and by_id["B_rtt400"]["inject_delta"] == -25 and by_id["B_rtt400"]["inject_count"] == 4
    assert by_id["D_h45_rtt200"]["host_fps"] == 45 and by_id["D_h45_rtt200"]["client_fps"] == 60 and by_id["D_h45_rtt200"]["inject_delta"] == -30
    assert by_id["C_l5_rotate"]["input_file"] == "Inputs/rotate_240.csv"
    assert all(item.fields["trial_seconds"] == 60 and item.reps == 5 for item in items)


def test_main_overlaps_carry_block_tags():
    _, items = plan("main", input_block_e="Inputs/straight.csv", inject_b=SUSTAINED)
    shared = {item.id: (item.blocks, item.aliases) for item in items if item.aliases}
    assert shared == {"A_mbase_a01": (["A", "B", "D"], ["B_rtt100", "D_h60_rtt100"]), "B_rtt200": (["B", "D"], ["D_h60_rtt200"]),
                      "C_l0_straight": (["C", "E"], ["E_character_rtt100"])}


def test_baseline_passes_no_cmc_values():
    _, items = plan("main")
    baseline = next(item for item in items if item.id == "E_baseline_rtt100")
    assert baseline.fields["pawn_type"] == "baseline" and baseline.labels["predict"] == "baseline"
    assert baseline.fields["mpes"] is None and baseline.fields["adj_interval"] is None


def test_variables_and_placeholders():
    with pytest.raises(SystemExit):
        rc.resolve("$nothing", {})
    with pytest.raises(SystemExit):
        rc.resolve("a$b", {"b": 1})
    item = rc.Condition("x", ["g"], [], 1, {"input_file": "TBD_S5"}, {})
    assert "TBD_S5" in rc.unready(rc.PlannedRun("p_x_r1", item, 1))
    bad = {"set": "t", "common": {"typo_field": 1}, "groups": {"g": {"id": "x"}}}
    with pytest.raises(SystemExit):
        rc.expand(bad, {})


def test_order_is_seeded_and_check_is_last():
    doc, items = plan("prelim")
    first = rc.build_plan(items, "p", 1, "all", None)
    assert [run.run_id for run in first] == [run.run_id for run in rc.build_plan(items, "p", 1, "all", None)]
    assert [run.run_id for run in first] != [run.run_id for run in rc.build_plan(items, "p", 2, "all", None)]
    assert first[-1].run_id == "p_load_check_r1" and first[-1].order == 59


def test_pass_shuffle_visits_each_condition_once_per_pass():
    doc, items = plan("main")
    runs = rc.build_plan(items, "m", 3, "pass", None)
    assert len(runs) == len(items) * 5
    assert {run.rep for run in runs[:len(items)]} == {1}
    assert len({run.condition.id for run in runs[:len(items)]}) == len(items)


@pytest.mark.parametrize("text, manifest, result, retry", [
    ("REFUSED input_missing: nope\n", None, "refused_input_missing", False),
    ("", {"result": "timeout", "problems": ["timeout"]}, "timeout", True),
    ("", {"result": "host_exit_code=12", "problems": ["host_exit_code=12"]}, "host_exit_code=12", False),
    ("", {"result": "ok", "problems": []}, "ok", False),
])
def test_outcome_decides_retry(tmp_path, monkeypatch, text, manifest, result, retry):
    monkeypatch.setattr(rc, "RUNS", tmp_path)
    if manifest:
        (tmp_path / "a").mkdir()
        (tmp_path / "a" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    out = rc.outcome_of("a", text)
    assert (out.result, out.retry) == (result, retry)


class Bench:
    """가짜 run_pair. 회차 이름별로 정한 결과를 차례로 낸다. 기본은 ok.
    ok:R1 = 다시 측정 규칙에 걸림, ok:qos = 표 4 QoS 확인 실패, connect = host_joined 전 timeout(접속 실패)."""

    def __init__(self, tmp_path, monkeypatch):
        self.runs, self.script, self.calls, self.pending = tmp_path, {}, [], {}
        dll = tmp_path / "fake.dll"
        dll.write_bytes(b"one")
        self.dll_path = dll
        monkeypatch.setattr(rc, "RUNS", tmp_path)
        monkeypatch.setattr(rc, "PROJECT_DLL", dll)
        monkeypatch.setattr(rc, "run_pair", self.run_pair)
        monkeypatch.setattr(rc, "engine_processes", lambda: [])
        monkeypatch.setattr(rc, "check_dll_fresh", lambda: None)
        monkeypatch.setattr(rc, "dirty_files", lambda: [])
        monkeypatch.setattr(rc, "git_head", lambda: "abc")
        # 실제 디스크 여유와 시스템 드라이브에 기대지 않는다(S10 계획 3.4절: C: 3 GB에서 14개가 실패했다)
        monkeypatch.setattr(rc, "free_gb", lambda path: 100.0)
        monkeypatch.setattr(rc, "SYSTEM_DRIVE", tmp_path)
        monkeypatch.setattr(rc, "rule_check", lambda run_dir, host_fps, rules: (
            self.pending.pop(run_dir.name, []), {"fg_left_ratio": 0.0, "host_over_25ms": 0, "host_over_50ms": 0}))
        monkeypatch.setattr(rc, "env_mismatches", lambda run_dir: [])
        monkeypatch.setattr(rc, "keep_awake", lambda on: None)

    def run_pair(self, cfg):
        self.calls.append(cfg.run_id)
        queue = self.script.get(cfg.run_id, [])
        result = queue.pop(0) if queue else "ok"
        if result == "interrupt":
            (self.runs / cfg.run_id).mkdir()
            (self.runs / cfg.run_id / "manifest.json").write_text(json.dumps({"result": "interrupted"}), encoding="utf-8")
            raise KeyboardInterrupt
        if result.startswith("REFUSED"):
            print(result)
            return 1
        if result == "ok:R1":
            self.pending[cfg.run_id] = ["R1 시행 중 클라이언트가 앞이 아닌 표본 10% 초과: 0.2"]
        status = "timeout" if result == "connect" else result.split(":")[0]
        qos = {"set": True, "control_mask": 1 if result == "ok:qos" else 5, "state_mask": 0}
        run_dir = self.runs / cfg.run_id
        run_dir.mkdir()
        manifest = {"result": status, "problems": [] if status == "ok" else [status], "project_dll": {"sha256": rc.dll_sha256()},
                    "stopped": {"host": {"code": 0}, "client": {"code": 0}}, "foreground": {"samples": 30, "client_samples": 30},
                    "git": {"commit": "abc", "dirty": False}, "kind": "measure", "qos": {"host": qos, "client": dict(qos)},
                    "stages_s": {} if result == "connect" else {"host_joined": 17.5}}
        (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return 0 if status == "ok" else 1

    def order(self) -> list[str]:
        doc, items = plan("prelim")
        return [run.run_id for run in rc.build_plan(items, "t", 1, doc["shuffle"], None) if run.condition.groups == ["A_inj"]]

    def rows(self, prefix="t"):
        with open(self.runs / f"{prefix}_progress.csv", encoding="utf-8", newline="") as file:
            return list(csv.DictReader(file))

    def go(self, *extra):
        return rc.main(["--set", "prelim", "--only", "A_inj", "--run-prefix", "t", "--seed", "1", "--gap-seconds", "0", *extra])

    def resume(self, *extra):
        return rc.main(["--set", "prelim", "--only", "A_inj", "--run-prefix", "t", "--resume", "--gap-seconds", "0", *extra])


@pytest.fixture
def bench(tmp_path, monkeypatch):
    return Bench(tmp_path, monkeypatch)


def test_all_ok_writes_labels_progress_status_and_summary(bench):
    assert bench.go() == 0
    assert len(bench.calls) == 3 and len(bench.rows()) == 3
    label = json.loads((bench.runs / bench.calls[0] / "condition.json").read_text(encoding="utf-8"))
    assert label["set"] == "prelim" and label["group"] == "A_inj" and label["seed"] == 1 and label["launch"]["adj_interval"] == 0.2
    assert label["verdict"] == "valid" and label["attempt"] == 1
    assert "유효 3, 다시 측정 0, 사람 확인 0, 안 돎 0" in (bench.runs / "t_summary.txt").read_text(encoding="utf-8")
    status = (bench.runs / "t_status.md").read_text(encoding="utf-8")
    assert "**끝났다.**" in status and "| 3 | 3 | 0 | 0 | 0 | 3 | 0 |" in status


def test_failure_goes_to_the_end_keeping_raw_data(bench):
    order = bench.order()
    bench.script[order[0]] = ["timeout", "ok"]
    assert bench.go() == 0
    assert bench.calls == order + [order[0]]
    assert (bench.runs / f"{order[0]}_fail1" / "manifest.json").exists() and (bench.runs / order[0] / "manifest.json").exists()
    rows = [row for row in bench.rows() if row["run_id"] == order[0]]
    assert [(row["attempt"], row["verdict"], row["requeue"]) for row in rows] == [("1", "rerun", "다시 넣음"), ("2", "valid", "유효")]
    assert rows[0]["reasons"] == "R3 실행 실패: timeout" and rows[0]["moved_to"] == f"{order[0]}_fail1" and rows[0]["connect_fail"] == "0"


def test_rule_hit_moves_to_redo_with_its_reason_and_is_replaced(bench):
    order = bench.order()
    bench.script[order[1]] = ["ok:R1", "ok"]
    assert bench.go() == 0
    assert bench.calls == order + [order[1]]
    moved = json.loads((bench.runs / f"{order[1]}_redo1" / "condition.json").read_text(encoding="utf-8"))
    assert moved["verdict"] == "rerun" and moved["reasons"][0].startswith("R1")
    assert json.loads((bench.runs / order[1] / "condition.json").read_text(encoding="utf-8"))["attempt"] == 2


def test_second_hit_of_the_same_run_is_left_for_a_person(bench):
    order = bench.order()
    bench.script[order[0]] = ["timeout", "timeout"]
    assert bench.go() == 1
    assert bench.calls.count(order[0]) == 2 and not (bench.runs / order[0]).exists()
    assert (bench.runs / f"{order[0]}_fail1").exists() and (bench.runs / f"{order[0]}_fail2").exists()
    assert "유효 2, 다시 측정 2(R3 2), 사람 확인 1" in (bench.runs / "t_summary.txt").read_text(encoding="utf-8")


def test_condition_cap_leaves_the_run_for_a_person(bench):
    bench.script[bench.order()[0]] = ["timeout"]
    assert bench.go("--max-replacements-per-condition", "0") == 1
    assert bench.rows()[0]["requeue"].startswith("사람 확인") and len(bench.calls) == 3


def test_total_cap_stops_the_batch(bench):
    order = bench.order()
    bench.script[order[0]], bench.script[order[1]] = ["timeout"], ["timeout"]
    assert bench.go("--max-replacements", "1") == 1
    assert bench.calls == order[:2]
    assert "상한 1회" in (bench.runs / "t_summary.txt").read_text(encoding="utf-8")


def test_three_connect_failures_in_a_row_stop(bench):
    for name in bench.order():
        bench.script[name] = ["connect"]
    assert bench.go() == 1
    assert bench.calls == bench.order()
    assert "연속 3회 접속 실패" in (bench.runs / "t_summary.txt").read_text(encoding="utf-8")
    assert [row["connect_fail"] for row in bench.rows()] == ["1", "1", "1"]


def test_streak_resets_after_a_valid_run(bench):
    order = bench.order()
    bench.script[order[0]], bench.script[order[2]] = ["timeout", "ok"], ["timeout", "ok"]
    assert bench.go("--max-consecutive-fails", "2") == 0


def test_config_error_stops_the_batch_without_requeue(bench):
    order = bench.order()
    bench.script[order[0]] = ["host_exit_code=12"]
    assert bench.go() == 1
    assert bench.calls == [order[0]] and (bench.runs / f"{order[0]}_fail1").exists()
    assert "코드 12" in (bench.runs / "t_summary.txt").read_text(encoding="utf-8")


def test_qos_violation_keeps_the_run_out_and_stops(bench):
    order = bench.order()
    bench.script[order[0]] = ["ok:qos"]
    assert bench.go() == 1
    assert bench.calls == [order[0]] and (bench.runs / f"{order[0]}_redo1").exists()
    assert "표 4" in bench.rows()[0]["reasons"]


def test_conflict_waits_and_retries(bench):
    bench.script["t_A_inj_d20_r1"] = ["REFUSED conflict: dotnet.exe"]
    assert bench.go() == 0
    assert bench.calls.count("t_A_inj_d20_r1") == 2 and len(set(bench.calls)) == 3


def test_stale_dll_refusal_stops_the_batch(bench):
    first = bench.order()[0]
    bench.script[first] = ["REFUSED dll_stale: newer sources"]
    assert bench.go() == 1
    assert bench.calls == [first]
    assert bench.rows()[0]["verdict"] == "refused" and bench.rows()[0]["requeue"] == "멈춤"


def test_consecutive_failures_stop_the_batch(bench):
    for name in ("d20", "d30", "d35"):
        bench.script[f"t_A_inj_{name}_r1"] = ["timeout", "timeout"]
    assert bench.go("--max-consecutive-fails", "2") == 1
    assert len(set(bench.calls)) == 2
    assert "연속 2회 다시 측정 사유" in (bench.runs / "t_summary.txt").read_text(encoding="utf-8")


def test_resume_runs_fresh_runs_first_then_flagged(bench):
    order = bench.order()
    bench.script[order[0]] = ["timeout"]
    assert bench.go("--max-runs", "2") == 1
    bench.calls.clear()
    assert bench.resume() == 0
    assert bench.calls == [order[2], order[0]]


def test_resume_skips_ok_and_reruns_interrupted_at_the_end(bench):
    order = bench.order()
    bench.script[order[1]] = ["interrupt"]
    assert bench.go() == 130
    assert bench.rows()[-1]["result"] == "interrupted" and bench.rows()[-1]["requeue"] == "끊김"
    bench.calls.clear()
    assert bench.resume() == 0
    assert bench.calls == [order[2], order[1]]
    assert (bench.runs / f"{order[1]}_fail1").exists()
    assert bench.rows()[-1]["note"] == f"끊긴 시도 폴더를 {order[1]}_fail1로 옮김"
    assert "유효 3" in (bench.runs / "t_summary.txt").read_text(encoding="utf-8")


def test_stop_file_stops_between_runs_and_blocks_the_next_start(bench, monkeypatch):
    real = bench.run_pair

    def stopping(cfg):
        code = real(cfg)
        (bench.runs / "t_STOP").write_text("", encoding="utf-8")
        return code

    monkeypatch.setattr(rc, "run_pair", stopping)
    assert bench.go() == 1 and len(bench.calls) == 1
    assert bench.resume() == 1 and len(bench.calls) == 1   # 파일이 있으면 시작하지 않는다
    (bench.runs / "t_STOP").unlink()
    monkeypatch.setattr(rc, "run_pair", real)
    assert bench.resume() == 0 and len(set(bench.calls)) == 3


def test_commit_change_stops_between_runs(bench, monkeypatch):
    heads = ["abc", "abc", "def"]   # 계획 만들 때, 첫 회차 전, 둘째 회차 전
    monkeypatch.setattr(rc, "git_head", lambda: heads.pop(0) if len(heads) > 1 else heads[0])
    assert bench.go() == 1 and len(bench.calls) == 1
    assert "커밋" in (bench.runs / "t_summary.txt").read_text(encoding="utf-8")


def test_trial_label_and_condition_filter(bench):
    code = rc.main(["--set", "main", "--conditions", "B_rtt400,D_h30_rtt200", "--reps", "1", "--trial", "--run-prefix", "tt",
                    "--seed", "20261102", "--gap-seconds", "0"])
    assert code == 0 and bench.calls == ["tt_B_rtt400_r1", "tt_D_h30_rtt200_r1"]
    label = json.loads((bench.runs / "tt_B_rtt400_r1" / "condition.json").read_text(encoding="utf-8"))
    assert label["set"] == "main_trial" and label["launch"]["inject_mode"] == "Pulse"
    assert json.loads((bench.runs / "tt_plan.json").read_text(encoding="utf-8"))["selected"] == bench.calls


def test_main_needs_trial_for_partial_runs(bench):
    with pytest.raises(SystemExit):
        rc.main(["--set", "main", "--reps", "1", "--run-prefix", "x"])
    with pytest.raises(SystemExit):
        rc.main(["--set", "main", "--only", "A", "--run-prefix", "x"])
    with pytest.raises(SystemExit):
        rc.main(["--set", "main", "--trial", "--reps", "1", "--run-prefix", "main"])


def test_max_runs_then_resume(bench):
    assert bench.go("--max-runs", "1") == 1
    assert len(bench.calls) == 1
    assert rc.main(["--set", "prelim", "--only", "A_inj", "--run-prefix", "t", "--resume", "--gap-seconds", "0"]) == 0
    assert len(set(bench.calls)) == 3


def test_flagged_run_moved_to_redo_is_rerun_by_resume_and_excluded_from_analysis(bench):
    """다시 측정 규칙에 걸린 회차의 절차: 폴더를 <id>_redo1로 옮기고 --resume. 옮긴 폴더는 --exclude로 뺀다(CLAUDE.md 체크리스트)."""
    assert bench.go() == 0
    name = bench.calls[1]
    (bench.runs / name).rename(bench.runs / f"{name}_redo1")
    bench.calls.clear()
    assert rc.main(["--set", "prelim", "--only", "A_inj", "--run-prefix", "t", "--resume", "--gap-seconds", "0"]) == 0
    assert bench.calls == [name]
    assert (bench.runs / f"{name}_redo1" / "manifest.json").exists() and (bench.runs / name / "manifest.json").exists()
    assert load.Path(f"{name}_redo1").match("*_redo*") and not load.Path(name).match("*_redo*")


def test_start_refuses_used_prefix_and_resume_refuses_other_seed(bench):
    bench.go("--max-runs", "1")
    with pytest.raises(SystemExit):
        bench.go()
    with pytest.raises(SystemExit):
        rc.main(["--set", "prelim", "--only", "A_inj", "--run-prefix", "t", "--resume", "--seed", "9"])


def test_resume_refuses_changed_values(bench):
    bench.go("--max-runs", "1")
    label = bench.runs / bench.calls[0] / "condition.json"
    data = json.loads(label.read_text(encoding="utf-8"))
    data["launch"]["rtt_ms"] = 50
    label.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit):
        rc.main(["--set", "prelim", "--only", "A_inj", "--run-prefix", "t", "--resume", "--gap-seconds", "0"])


def test_dll_change_stops_the_batch_and_blocks_resume(bench, monkeypatch):
    real = bench.run_pair

    def changing(cfg):
        code = real(cfg)
        bench.dll_path.write_bytes(b"two")
        manifest = bench.runs / cfg.run_id / "manifest.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["project_dll"]["sha256"] = rc.dll_sha256()
        manifest.write_text(json.dumps(data), encoding="utf-8")
        return code

    monkeypatch.setattr(rc, "run_pair", changing)
    assert bench.go() == 1
    assert len(bench.calls) == 1
    assert "DLL" in (bench.runs / "t_summary.txt").read_text(encoding="utf-8")
    assert rc.main(["--set", "prelim", "--only", "A_inj", "--run-prefix", "t", "--resume", "--gap-seconds", "0"]) == 1
    assert len(bench.calls) == 1


def test_preflight_stops_on_dirty_without_writing_plan(bench, monkeypatch):
    monkeypatch.setattr(rc, "dirty_files", lambda: ["?? Inputs/x.csv"])
    assert bench.go() == 1
    assert not (bench.runs / "t_plan.json").exists() and not bench.calls
    assert bench.go("--allow-dirty") == 0


def test_preflight_stops_on_unready_runs(bench, monkeypatch):
    monkeypatch.setattr(rc, "unready", lambda run: "입력 파일 없음")
    assert bench.go() == 1
    assert not bench.calls


def test_load_merges_condition_json_and_criteria_selects_tags(tmp_path):
    run_dir = tmp_path / "a"
    run_dir.mkdir()
    (run_dir / "manifest.json").write_text(json.dumps({"kind": "measure", "args": {}}), encoding="utf-8")
    (run_dir / "condition.json").write_text(json.dumps({"condition_id": "A_x", "block": "A,B,D", "group": "A", "rep": 2}), encoding="utf-8")
    run = load.Run(run_dir)
    assert run.manifest["condition_id"] == "A_x" and run.manifest["rep"] == 2
    assert conditions.condition_key({"condition_id": run.manifest["condition_id"]}) == "A_x"
    frame = pd.DataFrame({"block": ["A,B,D", "C", None, ""], "value": [1, 2, 3, 4]})
    assert criteria._select(frame, {"block": "B"})["value"].tolist() == [1]
    assert criteria._select(frame, {"block": "C"})["value"].tolist() == [2]
    assert criteria._select(frame, {"block": "D", "value": 2}).empty
