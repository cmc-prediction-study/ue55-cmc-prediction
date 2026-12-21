"""기존 회차로 S3 보고 수치를 다시 낸다. Runs/가 없으면 건너뛴다."""
import re

import pytest
import yaml

from analysis import h3, load, reuse, tables, validation
from analysis.s3_expected import EXPECTED

ROOT = reuse.REPO / "Runs"
NEEDED = sorted({run_id for run_id, *_ in EXPECTED} | {"s3_gap_logs"})
pytestmark = pytest.mark.skipif(not all((ROOT / name).exists() for name in NEEDED), reason="S3 회차 없음")


@pytest.fixture(scope="module")
def frame():
    reuse.use_root(ROOT)
    params = yaml.safe_load((reuse.REPO / "analysis" / "params.yaml").read_text(encoding="utf-8"))
    runs, skipped = load.collect(NEEDED, ROOT, [])
    assert not skipped
    return tables.per_run(runs, params)


@pytest.mark.parametrize("run_id, column, expected, digits", EXPECTED)
def test_same_as_s3_report(frame, run_id, column, expected, digits):
    assert round(float(frame.set_index("run_id").loc[run_id, column]), digits) == round(float(expected), digits)


@pytest.mark.parametrize("run_id", ["s3_loss5", "s3_loss30"])
def test_loss_count_same_as_loss_report(frame, run_id):
    """h3.rpc_table은 loss_report를 표로 다시 낸 것이다. 그 함수는 문자열만 돌려준다."""
    line = next(text for text in reuse.s3_crosscheck.loss_report(run_id) if text.startswith("- 보낸 RPC"))
    sent, lost = re.search(r"보낸 RPC (\d+), New가 안 온 RPC (\d+)", line).groups()
    row = frame.set_index("run_id").loc[run_id]
    assert (row["rpcs"], row["rpc_lost"]) == (int(sent), int(lost))


def test_threshold_totals_same_as_s3_report(frame):
    """S3 보고 3절: 6회차 합계 보낸 보정 699, 버린 보정 878."""
    six = frame[frame["run_id"].isin(("s3_force_logs", "s3_input_force_logs", "s3_host30_force_logs", "s3_adj02", "s3_loss5", "s3_loss30"))]
    assert (six["corr_sent"].sum(), six["corr_dropped"].sum()) == (699, 878)


def test_engine_log_totals_same_as_s3_report(frame):
    """S3 보고 3절의 5회차 합계. 표본이 있는 줄은 모두 100%다."""
    text = "\n".join(validation.log_section(frame))
    assert "보정 결정 | 706 | 706 | 706 | 100.0% |" in text
    assert "found=1 | 440 | 440 | 440 | 100.0% |" in text
    assert "ack (손실 0%) | 1281 | 1281 | 1281 | 100.0% |" in text
    assert "rejected | 2656 | 2656 | 2656 | 100.0% |" in text
    assert "srv_force` | 12 | 12 | 12 | 100.0% |" in text


def test_validation_all_reconciled(frame):
    assert " X " not in "".join(line for line in validation.reconcile_section(frame) if line.startswith("|"))


def test_decided_equals_sent_plus_dropped(frame):
    """전송 호출이 없는 프레임이 없으면 결정은 모두 전송이나 버림으로 끝난다."""
    data = frame.dropna(subset=["corr_sent"])
    assert ((data["corr_decided"] + data["corr_forced"]) == (data["corr_sent"] + data["corr_dropped"])).all()
