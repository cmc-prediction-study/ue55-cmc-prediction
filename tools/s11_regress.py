"""S11 순서 2 회귀 대조(읽기만). 옛 예비 결과(results/S9_prelim_check, S9 코드) 대 S11 코드로 다시 계산한 예비 59회차.
S11 도구가 판정 값을 바꾸지 않았는지 본다. 바뀌어야 하는 것은 S11-fix의 반응 지연 세 열뿐이다.
.venv/Scripts/python tools/s11_regress.py results/S9_prelim_check results/main/prelim_same_code [--out <md>]. 다르면 종료 1."""
import argparse
import sys
from pathlib import Path

import pandas as pd

CHANGED = {"reaction_ms", "reaction_frames", "reaction_low_ms"}  # S11-fix로 바뀌어야 하는 열(평균 → 중앙값)
ADDED = {"capsule_radius_cm", "corr_force_update", "reaction_missing", "reaction_mean_ms", "reaction_low_mean_ms", "rtt_high",
         *(f"{verb}_after_{name}" for name in ("decided", "forced", "force_update") for verb in ("skipped", "judged"))}


def equal(a: pd.Series, b: pd.Series) -> pd.Series:
    both_nan = a.isna() & b.isna()
    try:
        return both_nan | (a == b)
    except TypeError:
        return both_nan | (a.astype(str) == b.astype(str))


def compare(old_dir: Path, new_dir: Path) -> tuple[list[str], list[str]]:
    lines, problems = [], []
    old_cc, new_cc = (old_dir / "criteria_check.md").read_bytes(), (new_dir / "criteria_check.md").read_bytes()
    lines.append(f"- `criteria_check.md` 바이트 같음: {old_cc == new_cc} ({len(old_cc)} 바이트)")
    if old_cc != new_cc:
        problems.append("criteria_check.md가 다르다")
    old = pd.read_csv(old_dir / "per_run.csv").set_index("run_id")
    new = pd.read_csv(new_dir / "per_run.csv").set_index("run_id")
    lines.append(f"- 회차: 옛 {len(old)}, 새 {len(new)}, 같은 이름 {len(old.index.intersection(new.index))}")
    if set(old.index) != set(new.index):
        problems.append("회차 목록이 다르다")
    added, removed = sorted(set(new.columns) - set(old.columns)), sorted(set(old.columns) - set(new.columns))
    lines += [f"- 새 열 {len(added)}: {', '.join(added)}", f"- 없어진 열 {len(removed)}: {', '.join(removed) or '없음'}"]
    if set(added) != ADDED or removed:
        problems.append(f"열 차이가 예상과 다르다: 추가 {sorted(set(added) ^ ADDED)}, 제거 {removed}")
    new = new.loc[old.index]
    differ = {}
    for column in old.columns:
        if column in new.columns and not (mask := equal(old[column], new[column])).all():
            differ[column] = list(old.index[~mask])
    common = len(old.columns) - len(removed)
    lines.append(f"- 공통 열 {common}개 중 모든 회차 값이 같은 열 {common - len(differ)}개")
    lines += [f"  - 다른 열 `{column}`: {len(names)}회차 ({', '.join(names[:6])}{' …' if len(names) > 6 else ''})" for column, names in differ.items()]
    if set(differ) - CHANGED:
        problems.append(f"바뀌면 안 되는 열이 바뀌었다: {sorted(set(differ) - CHANGED)}")
    for new_column, old_column in (("reaction_mean_ms", "reaction_ms"), ("reaction_low_mean_ms", "reaction_low_ms")):
        mask = equal(old[old_column], new[new_column])
        lines.append(f"- 새 `{new_column}` = 옛 `{old_column}`(평균): {int(mask.sum())}/{len(mask)}회차")
        if not mask.all():
            problems.append(f"{new_column} ≠ 옛 {old_column}")
    judgment = pd.read_csv(new_dir / "judgment.csv")
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in old_cc.decode("utf-8").splitlines() if line.startswith("| H")]
    matched = 0
    for cells in rows:
        row = judgment[judgment["id"] == cells[0]].iloc[0]
        value = "" if pd.isna(row["value"]) else f"{row['value']:.4g}"
        if (value, row["status"]) == (cells[3], cells[5]):
            matched += 1
        else:
            problems.append(f"{cells[0]}: 옛 {cells[3]} {cells[5]}, 새 {value} {row['status']}")
    lines.append(f"- `judgment.csv` {len(judgment)}행(judging {sorted(set(judgment['judging']))}). 20항목 값·상태가 옛 `criteria_check.md`와 같음: {matched}/{len(rows)}")
    block_e = new[new["block"].fillna("").str.contains("E")].sort_values("condition_id")
    lines += ["", "S11-fix 전후(블록 E, 회차 값):", "", "| 회차 | 입력 시작 n | 안 움직임 | 고치기 전 평균(ms) | 고친 뒤 중앙값(ms) | 차(ms) |", "|---|---|---|---|---|---|"]
    lines += [f"| `{name}` | {int(row['reaction_onsets'])} | {int(row['reaction_missing'])} | {row['reaction_mean_ms']:.2f} | {row['reaction_ms']:.2f} | "
              f"{row['reaction_ms'] - row['reaction_mean_ms']:+.2f} |" for name, row in block_e.iterrows()]
    return lines, problems


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--out", type=Path, help="Markdown을 이 파일에도 쓴다")
    args = parser.parse_args()
    lines, problems = compare(args.old, args.new)
    text = "\n".join(["# 예비 59회차 회귀 대조(S11 순서 2)", "", f"옛 `{args.old.as_posix()}`(S9 코드) 대 새 `{args.new.as_posix()}`(S11 코드).", "", *lines, "",
                      "문제 없음." if not problems else "문제: " + "; ".join(problems), ""])
    print(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
