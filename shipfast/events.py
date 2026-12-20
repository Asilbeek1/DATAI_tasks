"""T5–T6: tracking events and delivery metrics."""
from __future__ import annotations

import datetime as dt
import json
import pathlib

import pandas as pd

from .parsing import parse_datetime

EVENT_FIELDS = ("event_id", "shipment_id", "type", "ts")


def _empty(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _parse_line(line: str):
    """Returns (event_id, shipment_id, type, ts) or None for a bad line."""
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    if any(_empty(obj.get(f)) for f in EVENT_FIELDS):
        return None
    try:
        ts = parse_datetime(obj["ts"])
    except ValueError:
        return None
    if ts is None:
        return None
    return str(obj["event_id"]), str(obj["shipment_id"]), str(obj["type"]), ts


def read_events(folder) -> tuple[pd.DataFrame, dict]:
    """T5. Read every *.jsonl file in folder -> (events DataFrame, stats dict)."""
    files = sorted(pathlib.Path(folder).glob("*.jsonl"), key=lambda p: p.name)
    stats = {"files": len(files), "lines": 0, "bad_lines": 0, "duplicates": 0, "events": 0}
    seen: set[str] = set()
    rows = []
    for path in files:
        with open(path, "rb") as fh:
            for raw_line in fh:
                line = raw_line.decode("utf-8", errors="replace").lstrip("\ufeff").strip()
                if not line:
                    continue
                stats["lines"] += 1
                parsed = _parse_line(line)
                if parsed is None:
                    stats["bad_lines"] += 1
                    continue
                if parsed[0] in seen:
                    stats["duplicates"] += 1
                    continue
                seen.add(parsed[0])
                rows.append(parsed)

    events = pd.DataFrame({
        "event_id": pd.Series([r[0] for r in rows], dtype=object),
        "shipment_id": pd.Series([r[1] for r in rows], dtype=object),
        "type": pd.Series([r[2] for r in rows], dtype=object),
        "ts": pd.Series([r[3] for r in rows], dtype="datetime64[us]"),
    })
    events = events.sort_values(["ts", "event_id"], kind="stable").reset_index(drop=True)
    stats["events"] = len(events)
    return events, stats


def _to_date(v):
    if v is None or v is pd.NaT:
        return None
    if isinstance(v, float) and v != v:
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    return pd.Timestamp(v).date()


def delivery_metrics(clean: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """T6. One row per clean shipment: shipment_id, delivered_at, transit_hours, on_time."""
    clean = clean.sort_values("shipment_id", kind="stable")
    created = pd.to_datetime(clean["created_at"])

    # earliest 'delivered' event per shipment that is not before created_at
    delivered_at: dict[str, dt.datetime] = {}
    if len(events):
        ev = events.loc[events["type"] == "delivered", ["shipment_id", "ts"]].copy()
        ev["ts"] = pd.to_datetime(ev["ts"])
        created_by_id = pd.Series(created.values, index=clean["shipment_id"].values)
        ev = ev[ev["shipment_id"].isin(created_by_id.index)]
        ev = ev[ev["ts"].values >= created_by_id.loc[ev["shipment_id"]].values]
        for sid, ts in ev.groupby("shipment_id")["ts"].min().items():
            delivered_at[sid] = ts.to_pydatetime()

    out = {"shipment_id": [], "delivered_at": [], "transit_hours": [], "on_time": []}
    for (_, row), created_ts in zip(clean.iterrows(), created):
        sid = row["shipment_id"]
        d_at = None if row["status"] == "cancelled" else delivered_at.get(sid)
        created_py = created_ts.to_pydatetime()
        hours = round((d_at - created_py).total_seconds() / 3600, 2) if d_at is not None else None
        promised = _to_date(row["promised_date"])
        on_time = bool(d_at.date() <= promised) if d_at is not None and promised is not None else None
        out["shipment_id"].append(sid)
        out["delivered_at"].append(d_at)
        out["transit_hours"].append(hours)
        out["on_time"].append(on_time)

    return pd.DataFrame({k: pd.Series(v, dtype=object) for k, v in out.items()})
