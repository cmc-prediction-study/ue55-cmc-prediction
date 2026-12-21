"""Runs/의 회차를 읽어 per_run, per_condition, 그림, 검증표, 판정 기준 대조표를 낸다. 원자료는 읽기만 한다."""
import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import yaml  # noqa: E402

from analysis import common, criteria, figures, load, reuse, tables, validation  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("items", nargs="+", help="회차 이름, 글롭(s3_*), 회차 폴더, Runs 폴더")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=REPO / "Runs", help="회차 이름을 찾을 폴더")
    parser.add_argument("--exclude", nargs="*", default=[], help="뺄 회차 이름 글롭")
    parser.add_argument("--include-check", action="store_true", help="kind가 check인 회차도 조건 표, 그림, 판정 대조에 넣는다")
    parser.add_argument("--ignore-block", action="store_true", help="판정 기준의 block 조건을 무시한다(도구 시험용)")
    parser.add_argument("--series", action="store_true", help="회차별 누적 오차 시계열을 series/에 쓴다")
    parser.add_argument("--params", type=Path, default=REPO / "analysis" / "params.yaml")
    parser.add_argument("--criteria", type=Path, default=REPO / "docs" / "criteria.yaml")
    parser.add_argument("--figures-dir", default="figures", help="--out 아래 그림 폴더 이름. S11 본 측정은 fig")
    parser.add_argument("--no-figures", action="store_true", help="그림을 그리지 않는다(예비 재계산)")
    args = parser.parse_args()

    reuse.use_root(args.root.resolve())
    params = yaml.safe_load(args.params.read_text(encoding="utf-8"))
    runs, skipped = load.collect(args.items, args.root.resolve(), args.exclude)
    if not runs:
        print("쓸 회차가 없다:", skipped)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "params_used.yaml").write_text(yaml.safe_dump(params, allow_unicode=True), encoding="utf-8")

    all_runs = tables.per_run(runs, params)
    chosen = all_runs["kind"].isin(("measure", "check") if args.include_check else ("measure",))
    # 실측 왕복의 높은 무리 표시. 판정에는 쓰지 않고 그림 표지와 민감도 절에만 쓴다(S11). 같은 분석 묶음 안에서 센다.
    all_runs.loc[chosen, "rtt_high"] = tables.rtt_high(all_runs[chosen])
    all_runs.to_csv(args.out / "per_run.csv", index=False, encoding="utf-8")
    used = all_runs[chosen]
    condition_frame = tables.per_condition(used)
    fit_frame = tables.fits(used, params["min_fit_levels"])
    condition_frame.to_csv(args.out / "per_condition.csv", index=False, encoding="utf-8")
    fit_frame.to_csv(args.out / "fits.csv", index=False, encoding="utf-8")
    (args.out / "per_condition.md").write_text(tables.markdown(condition_frame, fit_frame), encoding="utf-8")
    pulse_frame = tables.pulses(runs, used, params)  # 블록 B 순간형의 묶음별 행(H2 ②)
    if not pulse_frame.empty:
        pulse_frame.to_csv(args.out / "pulses.csv", index=False, encoding="utf-8")
    drawn = {} if args.no_figures else figures.draw_all(used, fit_frame, args.out / args.figures_dir, pulse_frame)
    (args.out / "validation.md").write_text(validation.markdown(all_runs, skipped), encoding="utf-8")
    note = f"대상 {len(used)}회차." + (" `check` 회차를 포함해 도구를 시험한 값이며 가설 판정이 아니다." if args.include_check else "")
    if args.ignore_block:
        note += " 기준의 block 조건을 무시했다."
    # 판정은 본 측정 회차만이다. 예비 측정이나 실행기 밖 회차가 섞이면 값은 대조일 뿐이다.
    judging = set(used["set"]) == {"main"} and not args.include_check and not args.ignore_block
    if not judging:
        note += " **본 측정(`set: main`) 회차만의 표가 아니므로 이 값은 가설 판정이 아니다.**"
    (args.out / "criteria_check.md").write_text(criteria.markdown(used, args.criteria, args.ignore_block, note, params, judging), encoding="utf-8")
    # 판정표: 값과 통과는 criteria_check.md와 같은 evaluate이고, n(회차·사건 수)과 주석을 더한다(S11).
    table = criteria.judgment_table(used, args.criteria, args.ignore_block, params, judging)
    summary = criteria.hypothesis_summary(table)
    table.to_csv(args.out / "judgment.csv", index=False, encoding="utf-8")
    summary.to_csv(args.out / "hypotheses.csv", index=False, encoding="utf-8")
    (args.out / "judgment.md").write_text(criteria.judgment_markdown(table, summary, note), encoding="utf-8")
    if args.series:
        series = args.out / "series"
        series.mkdir(exist_ok=True)
        for run in runs:
            if run.instrumented:
                common.error_series(run).to_csv(series / f"{run.id}_error.csv", index=False, encoding="utf-8")
    print(f"회차 {len(all_runs)}, 조건 표 {len(used)}, 뺀 회차 {len(skipped)}, 그림 {drawn} → {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
