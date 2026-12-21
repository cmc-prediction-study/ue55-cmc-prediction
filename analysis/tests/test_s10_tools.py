"""S10 도구: 사전 점검의 표 6 대조, 다시 측정 검사(등록 규칙), 분석의 대체 회차 제외, 요약의 무리 규칙."""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import check_env  # noqa: E402
import run_conditions as rc  # noqa: E402
import s10_precheck as pre  # noqa: E402
import s10_summary as summ  # noqa: E402

from analysis import load  # noqa: E402

PRELIM = REPO / "Runs" / "pre_E_character_rtt0_r1"


def test_precheck_table6_matches_registered_main():
    doc, decisions, _ = rc.load_set("main")
    items = {item.id: item for item in rc.expand(doc, decisions)}
    want = pre.expected_conditions()
    assert len(want) == 38 and set(items) == set(want)
    rows, bad = pre.compare(list(items.values()), want)
    assert bad == 0 and len(rows) == 38


def test_precheck_compare_catches_a_changed_value():
    doc, decisions, _ = rc.load_set("main")
    items = rc.expand(doc, decisions)
    want = pre.expected_conditions()
    want["B_rtt400"] = want["B_rtt400"] | {"inject_count": 3}
    rows, bad = pre.compare(items, want)
    assert bad == 1 and any("`B_rtt400`" in row and "X inject_count" in row for row in rows)


def make_run(root: Path, host_fps: int, fg=(60, 60), slow: int = 0, slow_s: float = 0.03) -> Path:
    run = root / f"r{host_fps}_{fg[1]}_{slow}_{slow_s}"
    run.mkdir()
    (run / "manifest.json").write_text(json.dumps({"args": {"host_fps": host_fps},
                                                   "foreground": {"samples": fg[0], "client_samples": fg[1], "during": [["UnrealEditor.exe", "client"]]}}),
                                       encoding="utf-8")
    for role, step in (("host", 1 / host_fps), ("client", 1 / 60)):
        rows, now = ["qpc_s,world_s,frame,role,delta_s,real_delta_s,trial_phase"], 100.0
        for index in range(int(60 / step)):
            delta = slow_s if role == "host" and 0 < index <= slow else step
            now += delta
            rows.append(f"{now:.6f},{now - 100:.6f},{index},{role},{delta:.6f},{delta:.6f},trial")
        (run / f"{role}_frame.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return run


@pytest.mark.parametrize("host_fps, fg, slow, slow_s, expected", [
    (60, (60, 54), 0, 0.03, []),          # 6/60 = 0.1. 엄격한 > 라 안 걸린다
    (60, (60, 53), 0, 0.03, ["R1"]),
    (60, (60, 60), 3, 0.03, []),
    (60, (60, 60), 4, 0.03, ["R2a"]),
    (45, (60, 60), 4, 0.03, ["R2b"]),
    (30, (60, 60), 0, 0.03, []),           # 30 fps는 모든 프레임이 33 ms다. 25 ms 규칙이 걸리면 안 된다
    (30, (60, 60), 4, 0.06, ["R2c"]),
])
def test_rule_check_uses_the_registered_rules(tmp_path, host_fps, fg, slow, slow_s, expected):
    reasons, values = rc.rule_check(make_run(tmp_path, host_fps, fg, slow, slow_s), host_fps, rc.load_rerun_rules())
    assert [reason.split(" ", 1)[0] for reason in reasons] == expected
    assert set(values) == {"fg_left_ratio", "host_over_25ms", "host_over_50ms"}


def test_rule_check_flags_a_run_without_foreground_samples(tmp_path):
    run = make_run(tmp_path, 60)
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    manifest["foreground"] = {"samples": 0, "client_samples": 0, "during": [["UnrealEditor.exe", "client"], ["Code.exe", "other"]]}
    (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    reasons, _ = rc.rule_check(run, 60, rc.load_rerun_rules())
    assert reasons == ["R1 확인 불가: 시행 중 앞 창 표본이 없다"]


@pytest.mark.skipif(not PRELIM.exists(), reason="예비 원자료가 없다(Runs/는 커밋하지 않는다)")
def test_rule_check_matches_prelim_per_run_and_flags_nothing():
    table = pd.read_csv(REPO / "results" / "S9_prelim_check" / "per_run.csv").set_index("run_id")
    rules = rc.load_rerun_rules()
    for run_id, row in table.iterrows():
        reasons, values = rc.rule_check(REPO / "Runs" / run_id, int(row["set_host_fps"]), rules)
        assert reasons == [], run_id
        assert values["host_over_25ms"] == row["host_over_25ms"] and values["host_over_50ms"] == row["host_over_50ms"], run_id
        assert abs(values["fg_left_ratio"] - row["fg_left_ratio"]) < 1e-9, run_id


@pytest.mark.skipif(not PRELIM.exists(), reason="예비 원자료가 없다")
def test_check_env_function_agrees_with_the_command():
    assert not [item.name for item, _, _, verdict in check_env.check(PRELIM) if verdict in ("X", check_env.NOT_FOUND)]
    assert rc.env_mismatches(PRELIM) == []


def test_collect_skips_runs_replaced_by_a_rerun(tmp_path):
    for name, verdict in (("a", "valid"), ("a_redo1", "rerun")):
        run_dir = tmp_path / name
        run_dir.mkdir()
        (run_dir / "manifest.json").write_text(json.dumps({"result": "ok", "args": {}}), encoding="utf-8")
        (run_dir / "condition.json").write_text(json.dumps({"verdict": verdict, "reasons": ["R1 x: 0.2"]}), encoding="utf-8")
        (run_dir / "host_frame.csv").write_text("frame\n", encoding="utf-8")
    runs, skipped = load.collect(["*"], tmp_path, [])
    assert [run.id for run in runs] == ["a"] and skipped[0][0] == "a_redo1" and "R1" in skipped[0][1]


def test_qos_ok_needs_both_processes():
    good = {"set": True, "control_mask": 5, "state_mask": 0}
    assert rc.qos_ok({"qos": {"host": good, "client": dict(good)}})
    assert not rc.qos_ok({"qos": {"host": good, "client": {"set": True, "readback_error": 5}}})
    assert not rc.qos_ok({"qos": {"host": good}})


def test_summary_clusters_use_the_group_minimum():
    table = pd.DataFrame({"set_rtt_ms": [100, 100, 100, 200, 200, 100], "set_host_fps": [60, 60, 60, 60, 60, 45],
                          "rtt_ms": [136.0, 137.5, 152.0, 236.0, 252.5, 160.0]})
    assert summ.clusters(table)["high"].tolist() == [False, False, True, False, True, False]


def test_raw_hashes_change_when_a_file_changes(tmp_path):
    (tmp_path / "p_a").mkdir()
    (tmp_path / "p_a" / "x.csv").write_text("1\n", encoding="utf-8")
    (tmp_path / "p_plan.json").write_text("{}", encoding="utf-8")
    (tmp_path / "p_STOP").write_text("", encoding="utf-8")
    first = summ.raw_hashes(tmp_path, "p")
    (tmp_path / "p_a" / "x.csv").write_text("2\n", encoding="utf-8")
    assert [row["name"] for row in first] == ["p_a", "p_plan.json"] and summ.raw_hashes(tmp_path, "p") != first
