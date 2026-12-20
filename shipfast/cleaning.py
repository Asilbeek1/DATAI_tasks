"""T4: shipment cleaning."""
from __future__ import annotations

import datetime as dt
import json
import pathlib

import pandas as pd

from .parsing import normalize_phone, parse_amount, parse_date, parse_datetime, parse_weight  # noqa: F401

CLEAN_COLUMNS = ["shipment_id", "customer_phone", "carrier_code", "origin_city", "dest_city", "created_at",
                 "promised_date", "weight_kg", "cost", "currency", "status", "updated_at"]

VALID_STATUSES = {"created", "in_transit", "delivered", "cancelled", "lost"}


def load_reference(data_dir) -> tuple[list[dict], dict]:
    """Given: returns (carriers, cities) from carriers.json and cities.json."""
    d = pathlib.Path(data_dir)
    carriers = json.loads((d / "carriers.json").read_text(encoding="utf-8"))["carriers"]
    cities = json.loads((d / "cities.json").read_text(encoding="utf-8"))
    return carriers, cities


def read_shipments(path) -> pd.DataFrame:
    """Given: every column as a string, empty cells as "" (not NaN)."""
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")


def normalize_status(value) -> str:
    """trim, lower-case, '-' and ' ' -> '_', and 'canceled' -> 'cancelled'."""
    s = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    return "cancelled" if s == "canceled" else s


def _city_lookup(cities: dict) -> dict[str, str]:
    """casefolded canonical name / alias -> canonical name (canonical names win over aliases)."""
    lookup: dict[str, str] = {}
    for canonical in cities:
        lookup[canonical.strip().casefold()] = canonical
    for canonical, aliases in cities.items():
        for alias in aliases:
            lookup.setdefault(alias.strip().casefold(), canonical)
    return lookup


def _cell(row, col) -> str:
    v = row.get(col, "")
    return "" if v is None or (isinstance(v, float) and v != v) else str(v)


def _validate(row, carrier_codes: set[str], lookup: dict[str, str]):
    """Returns (record, None) for a valid row or (None, reason) for the first failing rule."""
    try:
        created_at = parse_datetime(_cell(row, "created_at"))
        promised = parse_date(_cell(row, "promised_date"))
    except ValueError:
        return None, "BAD_DATE"
    if created_at is None:
        return None, "BAD_DATE"

    try:
        weight = parse_weight(_cell(row, "weight_kg"))
    except ValueError:
        return None, "BAD_WEIGHT"
    if weight is None or weight <= 0:
        return None, "BAD_WEIGHT"

    try:
        cost = parse_amount(_cell(row, "cost"))
    except ValueError:
        return None, "BAD_COST"
    if cost is None or cost <= 0:
        return None, "BAD_COST"

    carrier = _cell(row, "carrier_code").strip().upper()
    if carrier not in carrier_codes:
        return None, "UNKNOWN_CARRIER"

    origin = lookup.get(_cell(row, "origin_city").strip().casefold())
    dest = lookup.get(_cell(row, "dest_city").strip().casefold())
    if origin is None or dest is None:
        return None, "UNKNOWN_CITY"

    status = normalize_status(_cell(row, "status"))
    if status not in VALID_STATUSES:
        return None, "BAD_STATUS"

    return {
        "shipment_id": _cell(row, "shipment_id").strip(),
        "customer_phone": normalize_phone(_cell(row, "customer_phone")),
        "carrier_code": carrier,
        "origin_city": origin,
        "dest_city": dest,
        "created_at": created_at,
        "promised_date": promised,
        "weight_kg": weight,
        "cost": cost,
        "currency": _cell(row, "currency").strip().upper(),
        "status": status,
        "updated_at": parse_datetime(_cell(row, "updated_at")),
    }, None


def _updated_key(value: str) -> dt.datetime:
    try:
        return parse_datetime(value) or dt.datetime.min
    except ValueError:
        return dt.datetime.min


def clean_shipments(raw: pd.DataFrame, carriers: list[dict], cities: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """T4. Returns (clean, rejects). See TASKS.md for the exact rules, columns and order."""
    carrier_codes = {str(c["code"]).strip().upper() for c in carriers}
    lookup = _city_lookup(cities)

    rejects: list[tuple[int, str, str]] = []
    latest: dict[str, tuple[dt.datetime, int, dict]] = {}   # id -> (updated_at, row number, row)

    # steps 1 and 2: missing ids, then keep the latest version of every id
    records = raw.to_dict("records")
    for n, row in enumerate(records, start=1):
        sid = _cell(row, "shipment_id").strip()
        if not sid:
            rejects.append((n, "", "MISSING_ID"))
            continue
        key = _updated_key(_cell(row, "updated_at"))
        current = latest.get(sid)
        if current is None or key >= current[0]:             # equal -> the later row wins
            latest[sid] = (key, n, row)

    # step 3: validate the kept versions
    clean_rows = []
    for sid, (_, n, row) in latest.items():
        record, reason = _validate(row, carrier_codes, lookup)
        if reason:
            rejects.append((n, sid, reason))
        else:
            clean_rows.append(record)

    clean_rows.sort(key=lambda r: r["shipment_id"])
    clean = pd.DataFrame({
        col: pd.Series([r[col] for r in clean_rows], dtype=_CLEAN_DTYPES.get(col))
        for col in CLEAN_COLUMNS
    })
    rejects.sort(key=lambda r: r[0])
    rej = pd.DataFrame({
        "row": pd.Series([r[0] for r in rejects], dtype="int64"),
        "shipment_id": pd.Series([r[1] for r in rejects], dtype=object),
        "reason": pd.Series([r[2] for r in rejects], dtype=object),
    })
    return clean, rej


# object columns keep None / Decimal / date as real Python values (pandas 3 would turn None into NaN)
_CLEAN_DTYPES = {
    "shipment_id": object, "customer_phone": object, "carrier_code": object, "origin_city": object,
    "dest_city": object, "created_at": "datetime64[us]", "promised_date": object, "weight_kg": "float64",
    "cost": object, "currency": object, "status": object, "updated_at": "datetime64[us]",
}
