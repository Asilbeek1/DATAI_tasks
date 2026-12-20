"""T8: carrier report."""
from __future__ import annotations

import pandas as pd

REPORT_COLUMNS = ["carrier_code", "carrier_name", "shipments", "delivered", "on_time_rate",
                  "avg_transit_hours", "revenue_usd"]


def _missing(v) -> bool:
    return v is None or v is pd.NaT or (isinstance(v, float) and v != v)


def carrier_report(clean: pd.DataFrame, metrics: pd.DataFrame, carriers: list[dict], get_rate) -> pd.DataFrame:
    """T8. One row per carrier in carriers.json, sorted by carrier_code. get_rate(date, currency) -> float."""
    metric_by_id = {m["shipment_id"]: m for m in metrics.to_dict("records")}
    per_carrier: dict[str, list] = {}
    for row in clean.to_dict("records"):
        if row["status"] == "cancelled":
            continue                                        # cancelled shipments count nowhere
        per_carrier.setdefault(str(row["carrier_code"]).strip().upper(), []).append(row)

    rows = []
    for carrier in sorted(carriers, key=lambda c: c["code"]):
        shipments = per_carrier.get(str(carrier["code"]).strip().upper(), [])
        hours, on_time, revenue = [], [], 0.0
        delivered = 0
        for s in shipments:
            m = metric_by_id.get(s["shipment_id"], {})
            if not _missing(m.get("delivered_at")):
                delivered += 1
                if not _missing(m.get("transit_hours")):
                    hours.append(float(m["transit_hours"]))
            if not _missing(m.get("on_time")):
                on_time.append(bool(m["on_time"]))
            revenue += float(s["cost"]) / get_rate(pd.Timestamp(s["created_at"]).date(), s["currency"])
        rows.append({
            "carrier_code": carrier["code"],
            "carrier_name": carrier["name"],
            "shipments": len(shipments),
            "delivered": delivered,
            "on_time_rate": round(sum(on_time) / len(on_time), 4) if on_time else None,
            "avg_transit_hours": round(sum(hours) / len(hours), 2) if hours else None,
            "revenue_usd": round(revenue, 2) if shipments else 0.0,
        })

    df = pd.DataFrame(rows, columns=REPORT_COLUMNS)
    for col in ("on_time_rate", "avg_transit_hours"):       # keep real None, not NaN
        df[col] = pd.Series([r[col] for r in rows], dtype=object)
    df["shipments"] = df["shipments"].astype("int64")
    df["delivered"] = df["delivered"].astype("int64")
    df["revenue_usd"] = df["revenue_usd"].astype("float64")
    return df
