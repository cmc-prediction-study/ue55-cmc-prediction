"""회차 폴더를 읽는다. 타임스탬프 열은 문자열로 둔다(data_schema.md: 표끼리는 문자열로 비교)."""
import json
from pathlib import Path

import pandas as pd

from .reuse import run_stats

STAMP_COLUMNS = {"client_ts", "ts", "target_ts", "pending_ts", "first_ts", "last_ts", "overwritten_ts"}


class Run:
    def __init__(self, run_dir: Path):
        self.dir = Path(run_dir)
        self.id = self.dir.name
        self.manifest = json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))
        label = self.dir / "condition.json"  # S6 실행기가 쓴다. launch.py는 조건 라벨을 넣지 않는다
        if label.exists():
            self.manifest |= json.loads(label.read_text(encoding="utf-8"))
        self._tables = {}
        self._frames = {}
        self._summary = None

    @property
    def args(self) -> dict:
        return self.manifest["args"]

    @property
    def instrumented(self) -> bool:
        return (self.dir / "host_srv_send.csv").exists()

    def info(self, role: str) -> dict:
        return run_stats.rows(self.dir, f"{role}_run_info")[0]

    def table(self, name: str) -> pd.DataFrame | None:
        """`host_srv_move` 같은 파일 이름으로 읽는다. 없으면 None이다."""
        if name not in self._tables:
            path = self.dir / f"{name}.csv"
            self._tables[name] = read_table(path) if path.exists() else None
        return self._tables[name]

    def trial_frames(self, role: str) -> set[int]:
        if role not in self._frames:
            self._frames[role] = run_stats.trial_frames(self.dir, role)
        return self._frames[role]

    def trial(self, name: str) -> pd.DataFrame | None:
        """그 프로세스의 시행 구간 행만. 양쪽 표를 맞출 때는 s3_crosscheck.window를 쓴다."""
        table = self.table(name)
        if table is None:
            return None
        return table[table["frame"].isin(self.trial_frames(name.split("_")[0]))].reset_index(drop=True)

    def summary(self) -> dict | None:
        if self._summary is None:
            self._summary = run_stats.s3_summary(self.dir)
        return self._summary


def read_table(path: Path) -> pd.DataFrame:
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    for column in table.columns:
        if column not in STAMP_COLUMNS:
            try:
                table[column] = pd.to_numeric(table[column])
            except (ValueError, TypeError):
                pass
    return table


def collect(items: list[str], root: Path, exclude: list[str]) -> tuple[list[Run], list[tuple[str, str]]]:
    """이름, 글롭, 회차 폴더, Runs 폴더를 받는다. 쓸 수 없는 회차는 이유와 함께 돌려준다."""
    names = []
    for item in items:
        path = Path(item)
        if (path / "manifest.json").exists():
            names.append(path.name)
        elif path.is_dir():
            names += sorted(child.name for child in path.iterdir() if child.is_dir())
        else:
            names += sorted(child.name for child in root.glob(item) if child.is_dir())
    runs, skipped = [], []
    for name in dict.fromkeys(names):
        if any(Path(name).match(pattern) for pattern in exclude):
            skipped.append((name, "제외 패턴"))
            continue
        run_dir = root / name
        if not (run_dir / "manifest.json").exists():
            skipped.append((name, "manifest 없음"))
            continue
        run = Run(run_dir)
        if run.manifest.get("result") != "ok":
            skipped.append((name, f"result {run.manifest.get('result')}"))
        elif run.manifest.get("verdict", "valid") != "valid":  # 실행기(S10)가 다시 측정으로 대체한 시도
            skipped.append((name, "다시 측정으로 대체됨: " + " / ".join(run.manifest.get("reasons") or [])))
        elif not (run_dir / "host_frame.csv").exists():
            skipped.append((name, "frame 표 없음(S2 이전 회차)"))
        else:
            runs.append(run)
    return runs, skipped
