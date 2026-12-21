"""tools/의 기존 계산을 가져온다. 같은 계산을 두 번 만들지 않으려고 고치지 않고 그대로 쓴다."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import run_stats  # noqa: E402
import s3_crosscheck  # noqa: E402


def use_root(root: Path) -> None:
    """두 모듈은 회차 이름을 RUNS 아래에서 찾는다."""
    run_stats.RUNS = root
    s3_crosscheck.RUNS = root


def cells(markdown_row: str) -> list[str]:
    """s3_crosscheck의 표 행을 칸으로 나눈다. 이 함수들은 문자열만 돌려준다."""
    return [cell.strip() for cell in markdown_row.strip().strip("|").split("|")]
