from __future__ import annotations

import datetime as dt
import json
import pathlib

import pandas as pd

from .parsing import parse_datetime

EVENT_COLUMNS = ["event_id", "shipment_id", "type", "ts"]
REQUIRED_FIELDS = ("event_id", "shipment_id", "type", "ts")
METRIC_COLUMNS = ["shipment_id", "delivered_at", "transit_hours", "on_time"]


def _to_py_datetime(val) -> dt.datetime | None:
    if val is None or pd.isna(val):
        return None
    if isinstance(val, pd.Timestamp):
        return val.to_pydatetime()
    return val


def read_events(folder) -> tuple[pd.DataFrame, dict]:
    files = sorted(pathlib.Path(folder).glob("*.jsonl"), key=lambda p: p.name)
    lines = 0
    bad_lines = 0
    duplicates = 0
    seen_ids: set[str] = set()
    rows: list[dict] = []

    for path in files:
        with path.open("r", encoding="utf-8") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line:
                    continue
                lines += 1

                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    bad_lines += 1
                    continue

                if not isinstance(obj, dict):
                    bad_lines += 1
                    continue

                missing = False
                for key in REQUIRED_FIELDS:
                    val = obj.get(key)
                    if val is None or (isinstance(val, str) and not val.strip()):
                        missing = True
                        break
                if missing:
                    bad_lines += 1
                    continue

                try:
                    ts = parse_datetime(obj["ts"])
                except ValueError:
                    bad_lines += 1
                    continue

                if ts is None:
                    bad_lines += 1
                    continue

                event_id = str(obj["event_id"]).strip()
                shipment_id = str(obj["shipment_id"]).strip()
                event_type = str(obj["type"]).strip()

                if event_id in seen_ids:
                    duplicates += 1
                    continue

                seen_ids.add(event_id)
                rows.append(
                    {
                        "event_id": event_id,
                        "shipment_id": shipment_id,
                        "type": event_type,
                        "ts": ts,
                    }
                )

    events_df = pd.DataFrame(rows, columns=EVENT_COLUMNS)
    if not events_df.empty:
        events_df = events_df.sort_values(["ts", "event_id"], kind="mergesort").reset_index(drop=True)

    stats = {
        "files": len(files),
        "lines": lines,
        "bad_lines": bad_lines,
        "duplicates": duplicates,
        "events": len(events_df),
    }
    return events_df, stats


def delivery_metrics(clean: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    delivered_by_sid: dict[str, list[dt.datetime]] = {}
    if not events.empty:
        delivered = events[events["type"] == "delivered"]
        for sid, ts in zip(delivered["shipment_id"], delivered["ts"]):
            py_ts = _to_py_datetime(ts)
            if py_ts is not None:
                delivered_by_sid.setdefault(sid, []).append(py_ts)
        for ts_list in delivered_by_sid.values():
            ts_list.sort()

    rows: list[dict] = []
    for rec in clean.to_dict("records"):
        sid = rec["shipment_id"]
        status = rec["status"]
        created_at = _to_py_datetime(rec["created_at"])
        promised = rec["promised_date"]
        if promised is not None and pd.isna(promised):
            promised = None
        elif isinstance(promised, pd.Timestamp):
            promised = promised.date()

        delivered_at = None
        transit_hours = None
        on_time = None

        if status != "cancelled" and created_at is not None:
            for ts in delivered_by_sid.get(sid, ()):
                if ts >= created_at:
                    delivered_at = ts
                    break

            if delivered_at is not None:
                transit_hours = round((delivered_at - created_at).total_seconds() / 3600.0, 2)
                if promised is not None:
                    on_time = delivered_at.date() <= promised

        rows.append(
            {
                "shipment_id": sid,
                "delivered_at": delivered_at,
                "transit_hours": transit_hours,
                "on_time": on_time,
            }
        )

    df = pd.DataFrame(rows, columns=METRIC_COLUMNS)
    if not df.empty:
        df = df.sort_values("shipment_id", kind="mergesort").reset_index(drop=True)
    return df
