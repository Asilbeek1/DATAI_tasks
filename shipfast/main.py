"""T10: the pipeline.

    python -m shipfast.main --data data --out out --api-url http://localhost:8000 --api-key dev-key [--dsn ...]
"""
from __future__ import annotations

import argparse
import csv
import json
import pathlib
import sys

import pandas as pd

from .api import ApiClient
from .cleaning import CLEAN_COLUMNS, clean_shipments, load_reference, read_shipments
from .events import delivery_metrics, read_events
from .load import load_shipments
from .report import REPORT_COLUMNS, carrier_report


def _missing(v) -> bool:
    return v is None or v is pd.NaT or (isinstance(v, float) and v != v)


def _fmt_dt(v) -> str:
    return "" if _missing(v) else pd.Timestamp(v).strftime("%Y-%m-%d %H:%M:%S")


def _fmt_date(v) -> str:
    return "" if _missing(v) else pd.Timestamp(v).strftime("%Y-%m-%d")


def _fmt_num(v, digits: int) -> str:
    return "" if _missing(v) else f"{float(v):.{digits}f}"


def _fmt_bool(v) -> str:
    return "" if _missing(v) else ("true" if v else "false")


def _write_csv(path: pathlib.Path, header: list[str], rows) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def _clean_rows(clean: pd.DataFrame):
    for r in clean.to_dict("records"):
        yield [
            r["shipment_id"], "" if _missing(r["customer_phone"]) else r["customer_phone"],
            r["carrier_code"], r["origin_city"], r["dest_city"], _fmt_dt(r["created_at"]),
            _fmt_date(r["promised_date"]), _fmt_num(r["weight_kg"], 3),
            "" if _missing(r["cost"]) else f"{r['cost']:.2f}", r["currency"], r["status"],
            _fmt_dt(r["updated_at"]),
        ]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--api-url", required=True)
    ap.add_argument("--api-key", required=True)
    ap.add_argument("--dsn", help="optional: also load the clean shipments into PostgreSQL")
    a = ap.parse_args(argv)

    data, out = pathlib.Path(a.data), pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    # 1. reference data + shipments -> clean (T4)
    carriers, cities = load_reference(data)
    raw = read_shipments(data / "shipments.csv")
    clean, rejects = clean_shipments(raw, carriers, cities)

    # 2. events (T5) -> delivery metrics (T6)
    events, event_stats = read_events(data / "events")
    metrics = delivery_metrics(clean, events)

    # 3. carrier report with rates from the API (T7, T8); 4. customers (T7)
    client = ApiClient(a.api_url, a.api_key)
    report = carrier_report(clean, metrics, carriers, client.get_rate)
    customers = client.get_all_customers()

    # 5. optional load (T9)
    if a.dsn:
        load_shipments(clean, a.dsn)

    _write_csv(out / "clean_shipments.csv", CLEAN_COLUMNS, _clean_rows(clean))
    _write_csv(out / "rejects.csv", ["row", "shipment_id", "reason"],
               rejects[["row", "shipment_id", "reason"]].itertuples(index=False, name=None))
    _write_csv(out / "delivery_metrics.csv", ["shipment_id", "delivered_at", "transit_hours", "on_time"],
               ([m["shipment_id"], _fmt_dt(m["delivered_at"]), _fmt_num(m["transit_hours"], 2),
                 _fmt_bool(m["on_time"])] for m in metrics.to_dict("records")))
    _write_csv(out / "carrier_report.csv", REPORT_COLUMNS,
               ([r["carrier_code"], r["carrier_name"], r["shipments"], r["delivered"],
                 _fmt_num(r["on_time_rate"], 4), _fmt_num(r["avg_transit_hours"], 2),
                 _fmt_num(r["revenue_usd"], 2)] for r in report.to_dict("records")))

    by_reason = {k: int(v) for k, v in rejects["reason"].value_counts().sort_index().items()}
    summary = {
        "rows_read": len(raw),
        "clean": len(clean),
        "rejected": len(rejects),
        "rejects_by_reason": by_reason,
        "events": event_stats,
        "customers": len(customers),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
