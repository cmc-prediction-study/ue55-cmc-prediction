"""H2(블록 B): 재실행 수, 재실행 직후 오차, 화면상 보정 거리, 추가 보정."""
import math

import numpy as np
import pandas as pd
from scipy import stats

from .common import capsule_radius, percentiles

MOVE_ORDER = ("New", "Pending", "Old")
LOC = [f"after_loc_{axis}" for axis in "xyz"]
SERVER = [f"server_loc_after_{axis}" for axis in "xyz"]


def pair_replay_errors(replay: pd.DataFrame, move: pd.DataFrame) -> pd.DataFrame:
    """재실행마다 같은 client_ts의 서버 처리 뒤 위치를 찾는다. processed 행만 짝이 된다.
    rejected의 server_loc_after는 그 뒤 시점의 위치이고 zero_dt는 시간이 진행되지 않은 위치다."""
    by_stamp = dict(tuple(move.groupby("client_ts")))
    errors, status = [], []
    for row in replay.to_dict("records"):
        error, state = math.nan, "ok"
        group = by_stamp.get(row["last_ts"])
        if row["replay_count"] == 0:
            state = "no_replay"
        elif group is None:
            state = "no_server_row"
        elif (group["result"] == "processed").any():
            processed = group[group["result"] == "processed"].to_dict("records")
            server = min(processed, key=lambda move_row: MOVE_ORDER.index(move_row["move_type"]))
            error = math.dist([row[column] for column in LOC], [server[column] for column in SERVER])
        else:
            state = "not_processed"
        errors.append(error)
        status.append(state)
    return replay.assign(post_error_cm=errors, post_error_status=status)


def screen_distance(replay: pd.DataFrame, adjust: pd.DataFrame) -> pd.Series:
    """같은 batch_seq의 첫 cli_adjust.before_loc과 cli_replay.after_loc의 거리(data_schema.md)."""
    first = adjust[adjust["found"] == 1].sort_values("qpc_s").groupby("batch_seq").first()
    before = first.reindex(replay["batch_seq"])[[f"before_loc_{axis}" for axis in "xyz"]].to_numpy()
    return pd.Series(np.linalg.norm(replay[LOC].to_numpy() - before, axis=1), index=replay.index)


def extra_corrections(sent_s, window_s: float) -> pd.DataFrame:
    """보낸 보정의 시각을 받아 첫 보정마다 창 안에 이어진 보정을 찾는다. 첫 보정 = 직전 보정과 간격이 창보다 긴 보정."""
    times = np.asarray(sent_s)
    out = []
    for index, time in enumerate(times):
        if index == 0 or time - times[index - 1] > window_s:
            later = np.flatnonzero((times > time) & (times <= time + window_s))
            out.append({"first_index": index, "extra": len(later), "extra_indices": later.tolist()})
    return pd.DataFrame(out, columns=["first_index", "extra", "extra_indices"])


def with_replay_y(frame: pd.DataFrame) -> pd.DataFrame:
    """맞춤과 그림의 y. 저장 이동이 없어 0개인 재실행도 재실행이다. 그 열이 없는 표(옛 시험)는 replay_mean을 쓴다."""
    return frame.assign(replay_y=frame["replay_mean_all"] if "replay_mean_all" in frame else frame["replay_mean"])


def fit_line(rtt_ms, replay_count) -> dict:
    """실제 왕복 지연 대 재실행 수. 기울기는 왕복 100 ms당 개수다."""
    fit = stats.linregress(np.asarray(rtt_ms, float), np.asarray(replay_count, float))
    return {"slope_per_100ms": fit.slope * 100, "intercept": fit.intercept, "r2": fit.rvalue ** 2, "n": len(rtt_ms)}


def replay_table(run) -> pd.DataFrame | None:
    replay = run.trial("client_cli_replay")
    if replay is None or replay.empty:
        return None
    table = pair_replay_errors(replay, run.table("host_srv_move"))
    return table.assign(screen_cm=screen_distance(table, run.table("client_cli_adjust")))


def episode_last_indices(sent_s, gap_s: float) -> list[int]:
    """보정 묶음의 마지막 보정. 다음 보정까지 gap_s보다 길면 묶음이 끝난다."""
    times = np.asarray(sent_s)
    return [index for index in range(len(times)) if index + 1 == len(times) or times[index + 1] - times[index] > gap_s]


def _episode_last(table, sent, gap_s: float) -> dict:
    """묶음의 마지막 보정 뒤 재실행 직후 오차. 02 파일 H2의 '마지막 보정 뒤'다."""
    errors = table.drop_duplicates("target_ts").set_index("target_ts")["post_error_cm"]
    last = errors.reindex(sent["pending_ts"].iloc[episode_last_indices(sent["qpc_s"].to_numpy(), gap_s)])
    return {"post_error_last_n": len(last), "post_error_last_missing": int(last.isna().sum())} | percentiles(last.dropna().tolist(), "post_error_last_cm")


def _extra(run, table, window_s: float, suffix: str) -> dict:
    """크기는 보정 대상이 같은 재실행의 화면상 거리와 판정 오차다."""
    send = run.trial("host_srv_send")
    sent = send[send["result"] == "corr_sent"].reset_index(drop=True)
    chains = extra_corrections(sent["qpc_s"].to_numpy(), window_s)
    size = table.drop_duplicates("target_ts").set_index("target_ts")["screen_cm"]
    judged = run.table("host_srv_judge").drop_duplicates("client_ts").set_index("client_ts")["loc_diff_cm"]
    stamps = [sent["pending_ts"].iloc[i] for indices in chains["extra_indices"] for i in indices]
    out = {f"first_corrections_{suffix}": len(chains), f"extra_total_{suffix}": int(chains["extra"].sum()),
           f"extra_per_first_{suffix}": float(chains["extra"].mean()) if len(chains) else math.nan,
           f"extra_screen_median_{suffix}": float(size.reindex(stamps).median()) if stamps else math.nan,
           f"extra_loc_diff_median_{suffix}": float(judged.reindex(stamps).median()) if stamps else math.nan}
    return out


def pulse_rows(run, rtt_ms: float, params: dict) -> list[dict]:
    """H2 ②의 보정 묶음마다 한 행. 묶음과 끝 보정의 재실행 직후 오차는 _episode_last와 같은 계산이다(그림, 손 계산 대조용).
    pulse는 묶음 첫 보정 직전에 켜진 펄스 번호(srv_inject action on, 펄스 전이면 0)다. 펄스 하나가 묶음 하나인지 이것으로 본다."""
    if not run.instrumented:
        return []
    table = replay_table(run)
    send = run.trial("host_srv_send")
    sent = send[send["result"] == "corr_sent"].reset_index(drop=True)
    if table is None or sent.empty:
        return []
    gap_s = rtt_ms / 1e3 + params["episode_gap_intervals"] * float(run.info("host")["adj_interval_s"])
    ends = episode_last_indices(sent["qpc_s"].to_numpy(), gap_s)
    starts = [0] + [index + 1 for index in ends[:-1]]
    first = table.drop_duplicates("target_ts").set_index("target_ts")
    inject = run.table("host_srv_inject")
    on = inject[inject["action"] == "on"].sort_values("qpc_s") if inject is not None and len(inject) else None
    rows = []
    for number, (begin, end) in enumerate(zip(starts, ends), 1):
        stamp, began = sent["pending_ts"].iloc[end], float(sent["qpc_s"].iloc[begin])
        before = on[on["qpc_s"] <= began] if on is not None else None
        found = stamp in first.index
        rows.append({"run_id": run.id, "episode": number, "pulse": int(before["pulse_index"].iloc[-1]) if before is not None and len(before) else 0,
                     "corrections": end - begin + 1, "first_sent_qpc_s": began, "last_sent_qpc_s": float(sent["qpc_s"].iloc[end]), "pending_ts": stamp,
                     "replay_count": int(first.loc[stamp, "replay_count"]) if found else -1,
                     "post_error_cm": float(first.loc[stamp, "post_error_cm"]) if found else math.nan,
                     "post_error_status": first.loc[stamp, "post_error_status"] if found else "no_replay_row"})
    return rows


def metrics(run, rtt_ms: float, params: dict) -> dict:
    if not run.instrumented:
        return {}
    table = replay_table(run)
    if table is None:
        return {"replays": 0}
    radius = capsule_radius(run)
    counted = table[table["replay_count"] > 0]
    errors = counted["post_error_cm"].dropna().tolist()
    mpes = float(run.info("host")["mpes_cm2"])
    # replay_mean은 저장 이동이 남은 재실행만의 평균이다. 왕복이 짧으면 0개 재실행이 섞여 replay_mean_all과 갈린다.
    out = {"replays": len(table), "replay_mean": float(counted["replay_count"].mean()), "replay_mean_all": float(table["replay_count"].mean()),
           "replay_empty": len(table) - len(counted), "replay_median": float(counted["replay_count"].median()),
           "replay_max": int(counted["replay_count"].max()) if len(counted) else 0,
           "post_error_total": len(counted), "post_error_missing": len(counted) - len(errors),
           "post_error_not_processed": int((counted["post_error_status"] == "not_processed").sum()),
           "post_error_over_mpes": sum(error ** 2 > mpes for error in errors)}
    out |= percentiles(errors, "post_error_cm") | percentiles(table["screen_cm"].tolist(), "screen_cm")
    out |= {"post_error_median_ratio": out["post_error_cm_median"] / radius,
            "screen_median_ratio": out["screen_cm_median"] / radius}
    out |= _extra(run, table, rtt_ms / 1e3, "rtt")
    send = run.trial("host_srv_send")
    # 왕복만으로 자르면 왕복이 전송 간격보다 짧을 때 보정마다 끊긴다.
    gap_s = rtt_ms / 1e3 + params["episode_gap_intervals"] * float(run.info("host")["adj_interval_s"])
    out |= _episode_last(table, send[send["result"] == "corr_sent"], gap_s)
    return out | _extra(run, table, rtt_ms / 1e3 + params["extra_window_margin_s"], "wide")
