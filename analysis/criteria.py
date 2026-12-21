"""docs/criteria.yaml을 per_run 표에 대조해 criteria_check.md를 낸다. 기준 파일은 사전 등록(prereg-v1) 뒤에 고치지 않는다."""
import json
import math
import operator
from pathlib import Path

import pandas as pd
import yaml

from . import h2, h3

OPS = {"==": operator.eq, "<=": operator.le, ">=": operator.ge, "<": operator.lt, ">": operator.gt}
AGG = {"sum": "sum", "mean": "mean", "max": "max", "min": "min"}


def _select(frame: pd.DataFrame, where: dict) -> pd.DataFrame:
    for column, value in (where or {}).items():
        if column not in frame:
            return frame.iloc[:0]
        if column == "block":  # 겹치는 조건은 태그가 "A,B,D"다
            frame = frame[frame["block"].fillna("").astype(str).str.split(",").map(lambda tags: value in tags)]
        else:
            frame = frame[frame[column] == value]
    return frame


def _gap_histogram(frame: pd.DataFrame) -> dict[int, int]:
    total = {}
    for text in frame.get("gap_frames_hist", pd.Series(dtype=object)).dropna():
        for frames, count in json.loads(text).items():
            total[int(frames)] = total.get(int(frames), 0) + count
    return total


def _gap_share(frame: pd.DataFrame, item: dict) -> tuple[float, int]:
    total = _gap_histogram(frame)
    count = sum(total.values())
    return (sum(total.get(int(f), 0) for f in item["frames"]) / count if count else math.nan), len(frame)


def _gap_below(frame: pd.DataFrame, item: dict) -> tuple[float, int]:
    """item["frames_below"] 프레임보다 짧은 전송 간격의 개수. 간격이 하나도 없으면 값이 없다."""
    total = _gap_histogram(frame)
    if not total:
        return math.nan, len(frame)
    return float(sum(count for frames, count in total.items() if frames < item["frames_below"])), len(frame)


def _skip_share(frame: pd.DataFrame, item: dict) -> tuple[float, int]:
    """보정 결정 뒤 같은 프레임의 판정 중 건너뛴 비율(H1 ④). 그런 판정이 없으면 값이 없다."""
    if "skipped_after_correction" not in frame:
        return math.nan, 0
    data = frame.dropna(subset=["skipped_after_correction", "judged_after_correction"])
    skipped, judged = data["skipped_after_correction"].sum(), data["judged_after_correction"].sum()
    return (float(skipped / (skipped + judged)) if skipped + judged else math.nan), len(data)


def _fit_r2(frame: pd.DataFrame, item: dict) -> tuple[float, int]:
    if "replay_mean" not in frame:
        return math.nan, 0
    data = h2.with_replay_y(frame).dropna(subset=["replay_y"])
    if data["set_rtt_ms"].nunique() < item.get("min_levels", 3):
        return math.nan, len(data)
    return h2.fit_line(data["rtt_ms"], data["replay_y"])["r2"], len(data)


def _h3_value(frame: pd.DataFrame, item: dict) -> tuple[float, int]:
    data = frame.dropna(subset=["rpcs"]) if "rpcs" in frame else frame.iloc[:0]
    if data.empty:
        return math.nan, 0
    return h3.pooled(data)[item["metric"]], len(data)


SPECIAL = {"gap_frames_share": _gap_share, "gap_frames_below": _gap_below, "same_frame_skip_share": _skip_share, "replay_fit_r2": _fit_r2}
# 보정이 2개 이상인 회차에만 있는 열이다. 표에 없어도 오타가 아니다.
SOMETIMES = {"trip_excess_ms"}


def known_metric(name: str, frame: pd.DataFrame) -> bool:
    return name in SPECIAL or name in SOMETIMES or name.startswith("h3_") or name in frame


def measure(frame: pd.DataFrame, item: dict) -> tuple[float, int]:
    """측정값과 쓴 회차 수."""
    metric = item["metric"]
    if metric in SPECIAL:
        return SPECIAL[metric](frame, item) if not frame.empty else (math.nan, 0)
    if metric.startswith("h3_"):
        return _h3_value(frame, item)
    if metric not in frame:
        return math.nan, 0
    values = frame[metric].dropna()
    if values.empty:
        return math.nan, 0
    if "each_condition" in item:  # "모든 조건에서": 조건마다 agg로 모은 값을 each_condition으로 고른다
        by_condition = values.groupby(frame.loc[values.index, "condition_id"]).agg(AGG[item.get("agg", "mean")])
        return float(by_condition.agg(AGG[item["each_condition"]])), len(values)
    return float(values.agg(AGG[item.get("agg", "mean")])), len(values)


def _drop_conditions(frame: pd.DataFrame, rule: dict) -> tuple[pd.DataFrame, int]:
    """rule에 걸리는 회차가 하나라도 있는 조건을 통째로 뺀다. 뺀 조건 수를 함께 돌려준다."""
    if rule["metric"] not in frame or frame.empty:
        return frame, 0
    hit = OPS[rule["op"]](frame[rule["metric"]].fillna(0), rule["value"])
    names = set(frame.loc[hit, "condition_id"])
    return frame[~frame["condition_id"].isin(names)], len(names)


def evaluate(frame: pd.DataFrame, item: dict, ignore_block: bool) -> dict:
    where = {k: v for k, v in (item.get("where") or {}).items() if not (ignore_block and k == "block")}
    chosen = _select(frame, where)
    dropped = 0
    if "drop_conditions_if" in item:
        chosen, dropped = _drop_conditions(chosen, item["drop_conditions_if"])
    value, count = measure(chosen, item)
    basis = f"{count}회차"
    if dropped:
        basis += f", 뺀 조건 {dropped}"
    if "compare" in item:
        other_where = {k: v for k, v in item["compare"].items() if not (ignore_block and k == "block")}
        other, other_count = measure(_select(frame, other_where), item)
        value -= other
        basis = f"{count}회차 − {other_count}회차"
    for column in item.get("also") or []:
        if column in chosen:
            basis += f", {column} 합 {chosen[column].sum():g}"
    status = "자료 없음" if math.isnan(value) else "통과" if OPS[item["op"]](value, item["value"]) else "불통과"
    return {"id": item["id"], "hypothesis": item["hypothesis"], "text": item["text"], "value": value, "op": item["op"],
            "target": item["value"], "placeholder": item.get("placeholder", False), "status": status,
            "basis": f"{item.get('basis', '')} {basis}".strip()}


# 판정표(judgment.csv)의 n(회차·사건 수). 사건 = 그 항목이 본 표본이다(S11 계획 4.3절). per_run 열의 합이고, 특수 지표는 events()가 센다.
EVENTS = {"below_mpes_corrections": ("corr_decided", "보정 결정"), "good_above_mpes": ("judge_good", "정상 판정"),
          "gap_le_threshold": ("corr_sent", "보낸 보정"), "corr_dropped": ("corr_dropped", "버린 보정"),
          "replay_fit_r2": ("replays", "재실행"), "post_error_last_cm_max": ("post_error_last_n", "보정 묶음(펄스)"),
          "corr_decided": ("judge_rows", "NewMove 판정"), "h3_link_ratio": ("loss_events", "손실 사건"),
          "h3_speed_excess": ("loss_linked_wide", "연결된 손실"), "h3_speed_fisher_p": ("loss_linked_wide", "연결된 손실"),
          "trip_excess_ms": ("trip_pairs", "보낸 보정")}
CM_METRICS = {"post_error_last_cm_max"}  # 캡슐 반지름 대비를 함께 적는 위치 오차(cm)
# H1 ④의 보정 종류: (판정 결과, 결정 수 열, after_correction_by_kind의 이름). analysis/h1.py와 같다.
KINDS = (("correction_decided", "corr_decided", "decided"), ("forced", "corr_forced", "forced"), ("force_client_update", "corr_force_update", "force_update"))


def events(frame: pd.DataFrame, item: dict) -> tuple[int, str]:
    """그 항목의 사건 수와 이름."""
    metric = item["metric"]
    if metric in ("gap_frames_share", "gap_frames_below"):
        return sum(_gap_histogram(frame).values()), "보정 간격"
    if metric == "same_frame_skip_share":
        columns = ["skipped_after_correction", "judged_after_correction"]
        if any(column not in frame for column in columns):
            return 0, "보정 뒤 같은 프레임 판정"
        return int(frame[columns].fillna(0).to_numpy().sum()), "보정 뒤 같은 프레임 판정"
    column, label = EVENTS.get(metric, (None, "회차"))
    if column is None or column not in frame:
        return 0, label
    return int(frame[column].fillna(0).sum()), label


def _chosen(frame: pd.DataFrame, where: dict | None, item: dict, ignore_block: bool, drop: bool) -> pd.DataFrame:
    """evaluate와 같은 고르기(블록 태그, drop_conditions_if). 값은 evaluate만 낸다."""
    chosen = _select(frame, {k: v for k, v in (where or {}).items() if not (ignore_block and k == "block")})
    if drop and "drop_conditions_if" in item:
        chosen, _ = _drop_conditions(chosen, item["drop_conditions_if"])
    return chosen


def _total(frame: pd.DataFrame, column: str) -> int:
    return int(frame[column].fillna(0).sum()) if column in frame else 0


def detail(item: dict, before_drop: pd.DataFrame, chosen: pd.DataFrame, other: pd.DataFrame | None) -> tuple[dict, str]:
    """판정표 주석. 판정 값은 바꾸지 않고 근거만 펼친다(S11 승인 3, 5)."""
    metric = item["metric"]
    if metric == "same_frame_skip_share":
        parts = {kind: {"decided": _total(chosen, column), "skipped": _total(chosen, f"skipped_after_{name}"), "judged": _total(chosen, f"judged_after_{name}")}
                 for kind, column, name in KINDS}
        text = ("해석: 보정은 correction_decided, forced, force_client_update 세 종류다. 세 종류 모두 CharacterMovementComponent.cpp:10144의 같은 보정 가지로 들어가 "
                "10196에서 LastUpdateTime을 갱신하므로 그 뒤 같은 프레임 판정이 9950의 비교를 거친다. 판정은 합계로 한다. "
                "종류별(결정 수; 그 종류가 그 프레임의 첫 보정일 때 뒤 판정 중 건너뜀/전체): "
                + ", ".join(f"{kind} {p['decided']:,}; {p['skipped']:,}/{p['skipped'] + p['judged']:,}" for kind, p in parts.items()))
        return parts, text
    if metric == "h3_link_ratio":
        sides = {(item.get("where") or {}).get("input_file", "where"): chosen}
        if other is not None:
            sides[(item.get("compare") or {}).get("input_file", "compare")] = other
        parts = {name: {"linked": _total(part, "loss_linked_wide"), "events": _total(part, "loss_events")} for name, part in sides.items()}
        text = "손실 뒤 6 RPC 안에 보정으로 이어진 손실 사건/손실 사건: " + ", ".join(
            f"{name} {p['linked']}/{p['events']}" + (f" = {p['linked'] / p['events']:.4f}" if p["events"] else "") for name, p in parts.items())
        return parts, text
    if metric in ("h3_speed_excess", "h3_speed_fisher_p"):
        data = chosen.dropna(subset=["rpcs"]) if "rpcs" in chosen else chosen.iloc[:0]
        a, linked = _total(data, "loss_linked_wide_changing"), _total(data, "loss_linked_wide")
        changing, frames = _total(data, "speed_frames_changing"), _total(data, "speed_frames")
        cells = {"a": a, "b": linked - a, "c": changing - a, "d": frames - changing - (linked - a)}
        text = (f"Fisher 2×2 [[연결·속도 변화 a = {cells['a']}, 연결·변화 없음 b = {cells['b']}], [그 밖 시행 프레임·변화 c = {cells['c']}, "
                f"그 밖 시행 프레임·변화 없음 d = {cells['d']}]], 단측(큼). 연결 중 변화 {a}/{linked}, 시행 프레임 중 변화 {changing}/{frames}")
        return cells, text
    if "drop_conditions_if" in item:
        rule = item["drop_conditions_if"]
        hit = OPS[rule["op"]](before_drop[rule["metric"]].fillna(0), rule["value"]) if rule["metric"] in before_drop else pd.Series(False, index=before_drop.index)
        names = sorted(set(before_drop.loc[hit, "condition_id"].dropna()))
        return {"dropped": names}, f"뺀 조건({rule['metric']} {rule['op']} {rule['value']:g}): {', '.join(names) or '없음'}"
    return {}, ""


def judgment_row(frame: pd.DataFrame, item: dict, ignore_block: bool) -> dict:
    """판정표 한 행. 값·통과·근거는 evaluate 그대로이고, n(회차·사건 수), 캡슐 반지름 대비, 주석만 더한다."""
    row = evaluate(frame, item, ignore_block)
    before_drop = _chosen(frame, item.get("where"), item, ignore_block, drop=False)
    chosen = _chosen(frame, item.get("where"), item, ignore_block, drop=True)
    count, label = events(chosen, item)
    out = row | {"criterion": f"{item['op']} {item['value']:g}", "n_runs": measure(chosen, item)[1], "n_events": count, "event": label}
    other = None
    if "compare" in item:
        other = _chosen(frame, item["compare"], item, ignore_block, drop=False)
        out |= {"n_runs_compare": measure(other, item)[1], "n_events_compare": events(other, item)[0]}
    if item["metric"] in CM_METRICS and "capsule_radius_cm" in chosen:
        radius = chosen["capsule_radius_cm"].dropna().unique()
        out["capsule_radius_cm"] = float(radius[0]) if len(radius) == 1 else math.nan  # 여럿이면 회차별로 봐야 한다
        out["value_ratio"] = row["value"] / out["capsule_radius_cm"]
    parts, text = detail(item, before_drop, chosen, other)
    return out | {"detail": json.dumps(parts, ensure_ascii=False) if parts else "", "note": text}


def judgment_table(frame: pd.DataFrame, path: Path, ignore_block: bool, params: dict | None = None, judging: bool = True) -> pd.DataFrame:
    document = load_document(path, frame, params)
    table = pd.DataFrame([judgment_row(frame, item, ignore_block) for item in document["criteria"]])
    table.insert(0, "judging", judging)
    return table


def hypothesis_summary(table: pd.DataFrame) -> pd.DataFrame:
    """한 가설은 그 가설의 모든 항목이 통과일 때 맞음이다. 값이 없으면(자료 없음) 통과가 아니다(docs/criteria.yaml:12)."""
    rows = []
    for name, part in table.groupby("hypothesis", sort=False):
        left = part[part["status"] != "통과"]
        judging = bool(part["judging"].iloc[0])
        verdict = ("맞음" if left.empty else "틀림") if judging else ("기준과 모두 맞음(판정 아님)" if left.empty else "기준과 다름(판정 아님)")
        rows.append({"hypothesis": name, "items": len(part), "passed": int((part["status"] == "통과").sum()),
                     "failed": int((part["status"] == "불통과").sum()), "no_data": int((part["status"] == "자료 없음").sum()),
                     "verdict": verdict, "not_passed": " ".join(f"{r.id}({r.status})" for r in left.itertuples())})
    return pd.DataFrame(rows)


def _n_text(row: dict) -> str:
    text = f"{int(row['n_runs'])}회차·{int(row['n_events']):,} {row['event']}"
    if not pd.isna(row.get("n_runs_compare", math.nan)):
        text += f" − {int(row['n_runs_compare'])}회차·{int(row['n_events_compare']):,}"
    return text


def judgment_markdown(table: pd.DataFrame, summary: pd.DataFrame, note: str) -> str:
    """보고에 넣는 판정표. 칸: 항목 | 기준 | 측정값 | n(회차·사건 수) | 통과. 주석은 표 아래에 둔다."""
    lines = ["# 판정표", "", note, "", "| 항목 | 기준 | 측정값 | n(회차·사건 수) | 통과 |", "|---|---|---|---|---|"]
    for row in table.to_dict("records"):
        value = "" if math.isnan(row["value"]) else f"{row['value']:.4g}"
        if not pd.isna(row.get("value_ratio", math.nan)):
            value += f" cm (캡슐 반지름 {row['capsule_radius_cm']:g} cm의 {row['value_ratio']:.4f}배)"
        lines.append(f"| {row['id']} | {row['text']} ({row['criterion']}) | {value} | {_n_text(row)} | {row['status']} |")
    notes = [f"- {row['id']}: {row['note']}" for row in table.to_dict("records") if row.get("note")]
    if notes:
        lines += ["", "## 주석", "", *notes]
    lines += ["", "## 가설별", "", "| 가설 | 항목 | 통과 | 불통과 | 자료 없음 | 판정 | 통과하지 못한 항목 |", "|---|---|---|---|---|---|---|"]
    lines += [f"| {r.hypothesis} | {r.items} | {r.passed} | {r.failed} | {r.no_data} | {r.verdict} | {r.not_passed or '-'} |" for r in summary.itertuples()]
    return "\n".join(lines) + "\n"


def rerun_rows(frame: pd.DataFrame, rules: list[dict]) -> list[tuple[str, str]]:
    """다시 측정할 회차와 걸린 규칙. 실패 회차는 load.collect가 따로 뺀다."""
    out = []
    for rule in rules:
        if "metric" not in rule:
            continue
        chosen = _select(frame, rule.get("where") or {})
        if rule["metric"] in chosen:
            hit = chosen[OPS[rule["op"]](chosen[rule["metric"]], rule["value"])]
            out += [(row["run_id"], f"{rule['id']} {rule['text']}: {row[rule['metric']]:g}") for row in hit.to_dict("records")]
    return out


def check_definitions(document: dict, params: dict | None) -> None:
    """기준에 적은 계산 값이 분석에 실제로 쓴 값과 같은지 본다. 다르면 기준과 다른 것을 잰 것이다."""
    for key, value in (document.get("definitions") or {}).items():
        if params is not None and key in params and params[key] != value:
            raise SystemExit(f"기준의 {key}={value}가 분석 값 {params[key]}와 다르다")


def load_document(path: Path, frame: pd.DataFrame, params: dict | None = None) -> dict:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    check_definitions(document, params)
    for item in document["criteria"]:
        # 재실행 지표는 보정이 난 회차에만 있다. 주입 없는 회차만 넣으면 오타와 구분할 수 없어 검사하지 않는다.
        if "replay_mean" in frame and not known_metric(item["metric"], frame):
            raise SystemExit(f"기준 {item['id']}: 모르는 지표 {item['metric']}")
        if item["op"] not in OPS:
            raise SystemExit(f"기준 {item['id']}: 모르는 비교 {item['op']}")
    return document


def load(path: Path, frame: pd.DataFrame) -> list[dict]:
    return load_document(path, frame)["criteria"]


def markdown(frame: pd.DataFrame, path: Path, ignore_block: bool, note: str, params: dict | None = None, judging: bool = True) -> str:
    """judging이 거짓이면 예비 값이다. 표의 낱말도 판정으로 읽히지 않게 바꾼다."""
    document = load_document(path, frame, params)
    rows = [evaluate(frame, item, ignore_block) for item in document["criteria"]]
    lines = ["# 판정 기준 대조", "", note, ""]
    if any(row["placeholder"] for row in rows):
        lines += ["`*`는 자리표시값이다.", ""]
    head = "통과 여부" if judging else "기준과 대조(판정 아님)"
    lines += [f"| 기준 | 가설 | 문장 | 측정값 | 기준값 | {head} | 근거 |", "|---|---|---|---|---|---|---|"]
    for row in rows:
        value = "" if math.isnan(row["value"]) else f"{row['value']:.4g}"
        star = "*" if row["placeholder"] else ""
        lines.append(f"| {row['id']} | {row['hypothesis']} | {row['text']} | {value} | {row['op']} {row['target']:g}{star} | {row['status']} | {row['basis']} |")
    lines += ["", "## 다시 측정할 회차", ""]
    again = rerun_rows(frame, document.get("rerun_rules") or [])
    lines += [f"- `{name}`: {reason}" for name, reason in again] or ["없음."]
    return "\n".join(lines) + "\n"
