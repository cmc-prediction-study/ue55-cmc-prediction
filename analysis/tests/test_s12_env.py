"""S12 실행 환경 옵션 시험(docs/plans/S12_env_recheck.md 5.11절). 옵션을 끄면 S10 본 측정과 같은 명령줄이어야 한다."""
import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import run_conditions as rc  # noqa: E402
from cmclab import envcheck, envstats, launch  # noqa: E402
from cmclab.launch import LaunchConfig, build_commands  # noqa: E402

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "s10_cmdlines.json").read_text(encoding="utf-8"))
FIELDS = {item.name for item in dataclasses.fields(LaunchConfig)}
CORES = {bit: 1 for bit in range(16)} | {bit: 0 for bit in range(16, 24)}   # 이 PC(1부 4.1절)


def _cmdlines(cfg: LaunchConfig) -> tuple[str, str]:
    host, client = build_commands(cfg, launch.RUNS / cfg.run_id)
    return subprocess.list2cmdline(host), subprocess.list2cmdline(client)


@pytest.mark.parametrize("name", sorted(FIXTURE))
def test_options_off_reproduces_s10_cmdlines(name):
    saved = FIXTURE[name]
    cfg = LaunchConfig(**{key: value for key, value in saved["args"].items() if key in FIELDS})
    assert _cmdlines(cfg) == (saved["host_cmdline"], saved["client_cmdline"])
    # s10 프로필을 거쳐도 같다(우선순위·친화도·코어 수·고정 프레임 모두 끔)
    env_fields = rc.env_launch(rc.load_env(REPO / "envs" / "s10.yaml"))
    merged = dataclasses.replace(cfg, **env_fields)
    assert _cmdlines(merged) == (saved["host_cmdline"], saved["client_cmdline"])
    assert launch.creation_flags(merged) == 0 and not launch.placed(merged)


def test_env_args_only_add_what_is_on():
    saved = FIXTURE["main_D_h45_rtt100_r1"]
    base = LaunchConfig(**{key: value for key, value in saved["args"].items() if key in FIELDS})
    host0, client0 = build_commands(base, launch.RUNS / base.run_id)
    on = dataclasses.replace(base, **rc.env_launch(rc.load_env(REPO / "envs" / "pilot_c.yaml")))
    host1, client1 = build_commands(on, launch.RUNS / on.run_id)
    assert host1[:len(host0)] == host0 and client1[:len(client0)] == client0
    assert host1[len(host0):] == ["-corelimit=8", "-TaskGraphUseDynamicThreadCreation=0",
                                  "-ini:Engine:[/Script/Engine.Engine]:bUseFixedFrameRate=True",
                                  "-ini:Engine:[/Script/Engine.Engine]:FixedFrameRate=45"]
    assert client1[len(client0):] == ["-corelimit=8", "-TaskGraphUseDynamicThreadCreation=0"]   # 고정 프레임은 호스트만
    assert launch.creation_flags(on) == 0x4 | 0x80


def test_env_profiles():
    b = rc.load_env(REPO / "envs" / "pilot_b.yaml")
    assert b["affinity"] == {"host": 0x0000FF, "client": 0x00FF00, "runner": 0xFF0000} and b["checks"]["game_mode"] == "off"
    assert rc.env_problems(b, CORES) == []
    main2 = rc.load_env(REPO / "envs" / "main2.yaml")
    assert main2["checks"]["stop"] == ["stop_common", "stop_main2"] and main2["checks"]["ac_power"] is True
    assert rc.load_env(REPO / "envs" / "pilot_c.yaml")["fixed_frame"] is True
    assert "fixed_frame" not in rc.env_launch(main2)                     # dfixed는 조건 값으로만 켠다
    bad = b | {"affinity": {"host": 0x0001FF, "client": 0x00FF00, "runner": 0xFF0000}}
    assert any("겹친다" in text for text in rc.env_problems(bad, CORES))
    bad = b | {"affinity": {"host": 0x0F0000, "client": 0x00FF00, "runner": 0x00000F}}
    texts = rc.env_problems(bad, CORES)
    assert any("host 마스크가 성능 코어 밖" in text for text in texts) and any("runner" in text for text in texts)


def test_env_profile_rejects_realtime_and_unknown_keys(tmp_path):
    path = tmp_path / "x.yaml"
    path.write_text("name: x\npriority: realtime\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        rc.load_env(path)
    path.write_text("name: x\naffinity_host: 1\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        rc.load_env(path)


def _snap(names, **state):
    procs = [{"pid": index + 100, "ppid": 4, "name": name} for index, name in enumerate(names)] + [{"pid": 4, "ppid": 0, "name": "SearchHost"}]
    return {"at": "t", "ac": True, "scheme": "381b4222-f694-41f0-9685-ff5bb260df2e", "overlay": "balanced",
            "game_mode": "off", "processes": procs} | state


def test_envcheck_rules():
    lists = rc.load_lists()
    pilot = rc.load_env(REPO / "envs" / "pilot_b.yaml")["checks"]
    main2 = rc.load_env(REPO / "envs" / "main2.yaml")["checks"]
    snap = _snap(["Code", "Discord", "msedgewebview2", "explorer"])
    assert [p["name"] for p in envcheck.forbidden(snap, pilot, lists)] == ["Discord"]
    assert sorted(p["name"] for p in envcheck.forbidden(snap, main2, lists)) == ["Code", "Discord"]
    assert "부모 SearchHost" in envcheck.describe(envcheck.warned(snap, pilot, lists))
    assert envcheck.fatal(snap, pilot) == []
    assert len(envcheck.fatal(_snap([], ac=False, game_mode="on(default)", overlay="best_performance"), pilot)) == 3
    before = _snap(["Discord"])["processes"]
    after = _snap(["Discord", "OneDrive"])["processes"]
    fresh = envcheck.new_since(before, envcheck.forbidden({"processes": after}, pilot, lists))
    assert [p["name"] for p in fresh] == ["OneDrive"]                      # 시행 전부터 있던 Discord는 기록만


def test_dfixed_plan():
    doc, decisions, _ = rc.load_set("dfixed")
    items = rc.expand(doc, decisions)
    runs = rc.build_plan(items, "x", 20261102, doc["shuffle"], None, rc.env_launch(rc.load_env(REPO / "envs" / "main2.yaml")))
    assert len(runs) == 30 and doc["set"] == "dfixed"
    assert all(run.config().fixed_frame and run.condition.blocks == ["D"] and run.config().priority == "high" for run in runs)
    assert sorted({(run.config().host_fps, run.config().rtt_ms) for run in runs}) == [(30, 100), (30, 200), (45, 100), (45, 200),
                                                                                      (60, 100), (60, 200)]


def test_main_without_env_is_refused():
    with pytest.raises(SystemExit):
        rc.main(["--set", "main", "--run-prefix", "zz_s12_test", "--seed", "1"])


@pytest.mark.skipif(not (launch.RUNS / "main_C_l0_straight_r1").exists(), reason="main 원자료 없음")
def test_envstats_on_a_main_run():
    data = envstats.summarize(launch.RUNS / "main_C_l0_straight_r1")
    assert 3500 < data["frames"]["host"]["real_ms"]["n"] < 3700
    assert abs(data["clock"]["host"]["drift_ms"]) < 2 and data["frames"]["host"]["fixed_share"] == 0.0
    assert data["paths"]["pairs"] > 100 and 100 < data["paths"]["path_ms"]["median"] < 200
