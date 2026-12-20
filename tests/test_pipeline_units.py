import datetime as dt
from decimal import Decimal

import pandas as pd
import pytest
import requests

from shipfast.api import ApiClient, ApiError
from shipfast.cleaning import clean_shipments
from shipfast.events import delivery_metrics, read_events
from shipfast.report import carrier_report

CARRIERS = [{"code": "SWF", "name": "Swift", "active": True}, {"code": "ORZ", "name": "Orzu", "active": False}]
CITIES = {"Tashkent": ["toshkent", "ташкент"], "Bukhara": ["buxoro"]}
COLS = ["shipment_id", "customer_phone", "carrier_code", "origin_city", "dest_city", "created_at",
        "promised_date", "weight_kg", "cost", "currency", "status", "updated_at"]


def raw_row(**kw):
    base = dict(shipment_id="SF-1", customer_phone="90 123 45 67", carrier_code=" swf ", origin_city="ТАШКЕНТ",
                dest_city="buxoro", created_at="03.11.2026 10:00", promised_date="", weight_kg="1,5",
                cost="125 000", currency=" uzs", status="IN-TRANSIT", updated_at="2026-11-03 12:00:00")
    base.update(kw)
    return base


def make_raw(*rows):
    return pd.DataFrame(list(rows), columns=COLS, dtype=str)


# ---------------------------------------------------------------- T4
def test_clean_happy_path_and_types():
    clean, rej = clean_shipments(make_raw(raw_row()), CARRIERS, CITIES)
    assert len(rej) == 0 and list(clean.columns) == COLS
    r = clean.iloc[0]
    assert (r.carrier_code, r.origin_city, r.dest_city, r.currency, r.status) == ("SWF", "Tashkent", "Bukhara", "UZS", "in_transit")
    assert r.customer_phone == "+998901234567" and r.weight_kg == 1.5 and r.cost == Decimal("125000.00")
    assert r.promised_date is None and r.created_at == dt.datetime(2026, 11, 3, 10, 0)


def test_clean_latest_version_and_ties_and_missing_id():
    rows = [
        raw_row(shipment_id="A", updated_at="2026-11-03 12:00:00", cost="100"),
        raw_row(shipment_id="A", updated_at="2026-11-03 13:00:00", cost="200"),   # latest
        raw_row(shipment_id="B", updated_at="2026-11-03 12:00:00", cost="1"),
        raw_row(shipment_id="B", updated_at="2026-11-03 12:00:00", cost="2"),     # tie -> later row wins
        raw_row(shipment_id="  ", cost="9"),
        raw_row(shipment_id="C", updated_at="2026-11-03 10:00:00"),               # valid older version...
        raw_row(shipment_id="C", updated_at="2026-11-03 11:00:00", weight_kg="0"),  # ...invalid latest
    ]
    clean, rej = clean_shipments(make_raw(*rows), CARRIERS, CITIES)
    assert clean.shipment_id.tolist() == ["A", "B"]
    assert clean.cost.tolist() == [Decimal("200.00"), Decimal("2.00")]
    assert rej.values.tolist() == [[5, "", "MISSING_ID"], [7, "C", "BAD_WEIGHT"]]


@pytest.mark.parametrize("override,reason", [
    (dict(created_at=""), "BAD_DATE"), (dict(created_at="31.11.2026 10:00"), "BAD_DATE"),
    (dict(promised_date="soon"), "BAD_DATE"), (dict(weight_kg=""), "BAD_WEIGHT"), (dict(weight_kg="-1"), "BAD_WEIGHT"),
    (dict(cost="n/a"), "BAD_COST"), (dict(cost="0"), "BAD_COST"), (dict(carrier_code="XXX"), "UNKNOWN_CARRIER"),
    (dict(dest_city="Paris"), "UNKNOWN_CITY"), (dict(status="returned??"), "BAD_STATUS"),
    (dict(created_at="", weight_kg="", cost=""), "BAD_DATE"),           # first applicable reason wins
    (dict(cost="", carrier_code="XXX"), "BAD_COST"),
])
def test_clean_reject_reasons(override, reason):
    clean, rej = clean_shipments(make_raw(raw_row(**override)), CARRIERS, CITIES)
    assert len(clean) == 0 and rej.reason.tolist() == [reason]


def test_status_normalisation():
    for s, want in [("Canceled", "cancelled"), (" in transit ", "in_transit"), ("DELIVERED", "delivered"), ("Lost", "lost")]:
        clean, _ = clean_shipments(make_raw(raw_row(status=s)), CARRIERS, CITIES)
        assert clean.status.iloc[0] == want


# ---------------------------------------------------------------- T5 / T6
def test_read_events(tmp_path):
    (tmp_path / "b.jsonl").write_text('{"event_id":"E1","shipment_id":"S","type":"delivered","ts":"2026-11-01T00:00:00Z"}\n')
    (tmp_path / "a.jsonl").write_text(
        '{"event_id":"E1","shipment_id":"S","type":"in_transit","ts":"2026-11-01T01:00:00+05:00"}\n'
        "\n   \n"
        '{"event_id":"E2","shipment_id":"S","type":"x"\n'                       # truncated
        '[1,2]\n'
        '{"event_id":"E3","shipment_id":"","type":"x","ts":"2026-11-01T01:00:00Z"}\n'
        '{"event_id":"E4","shipment_id":"S","type":"x","ts":"nope"}\n'
        '{"event_id":"E5","shipment_id":"S","type":"picked_up","ts":"2026-11-01T01:00:00+03:00"}\n')
    (tmp_path / "ignored.txt").write_text("x")
    ev, st = read_events(tmp_path)
    assert st == {"files": 2, "lines": 7, "bad_lines": 4, "duplicates": 1, "events": 2}
    assert ev.event_id.tolist() == ["E5", "E1"] or ev.event_id.tolist() == ["E1", "E5"]
    assert ev.set_index("event_id").ts["E1"] == dt.datetime(2026, 11, 1, 1, 0)   # first occurrence kept (a.jsonl)
    assert ev.set_index("event_id").ts["E5"] == dt.datetime(2026, 11, 1, 3, 0)


def test_delivery_metrics():
    rows = [raw_row(shipment_id=i, promised_date=p, status=s, created_at="2026-11-03 10:00")
            for i, p, s in [("A", "2026-11-04", "in_transit"), ("B", "2026-11-03", "delivered"),
                            ("C", "", "delivered"), ("D", "2026-11-10", "cancelled"), ("E", "2026-11-10", "created")]]
    clean, _ = clean_shipments(make_raw(*rows), CARRIERS, CITIES)
    t = lambda s: dt.datetime.fromisoformat(s)
    events = pd.DataFrame([
        ("1", "A", "delivered", t("2026-11-04 09:00")), ("2", "A", "delivered", t("2026-11-02 09:00")),  # broken clock
        ("3", "A", "delivered", t("2026-11-06 09:00")), ("4", "B", "delivered", t("2026-11-04 00:00")),
        ("5", "C", "delivered", t("2026-11-03 12:30")), ("6", "D", "delivered", t("2026-11-04 09:00")),
        ("7", "E", "picked_up", t("2026-11-04 09:00")), ("8", "ZZZ", "delivered", t("2026-11-04 09:00")),
    ], columns=["event_id", "shipment_id", "type", "ts"])
    m = delivery_metrics(clean, events).set_index("shipment_id")
    assert m.loc["A", "delivered_at"] == t("2026-11-04 09:00") and m.loc["A", "transit_hours"] == 23.0 and m.loc["A", "on_time"] is True
    assert m.loc["B", "on_time"] is False and m.loc["B", "transit_hours"] == 14.0
    assert m.loc["C", "transit_hours"] == 2.5 and m.loc["C", "on_time"] is None
    assert m.loc["D", "delivered_at"] is None and m.loc["D", "on_time"] is None
    assert m.loc["E", "delivered_at"] is None and len(m) == 5


# ---------------------------------------------------------------- T7
class Resp:
    def __init__(self, status, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def json(self):
        return self._body


def client_with(monkeypatch, script, **kw):
    calls, sleeps = [], []

    def fake_get(url, headers=None, params=None, timeout=None):
        calls.append((url, params, headers, timeout))
        item = script[min(len(calls) - 1, len(script) - 1)]
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(requests, "get", fake_get)
    return ApiClient("http://x", "k", sleep=sleeps.append, **kw), calls, sleeps


def test_retry_backoff_and_retry_after(monkeypatch):
    c, calls, sleeps = client_with(monkeypatch, [Resp(503), Resp(429, headers={"Retry-After": "3"}),
                                                 requests.Timeout(), Resp(200, {"ok": 1})])
    assert c.get_json("/p", {"a": 1}) == {"ok": 1}
    assert sleeps == [0.5, 3.0, 2.0] and len(calls) == 4
    assert calls[0][0] == "http://x/p" and calls[0][2] == {"X-API-Key": "k"} and calls[0][3] == 2.0


def test_gives_up_after_max_retries(monkeypatch):
    c, calls, sleeps = client_with(monkeypatch, [Resp(500)], max_retries=2)
    with pytest.raises(ApiError) as e:
        c.get_json("/p")
    assert e.value.status == 500 and len(calls) == 3 and sleeps == [0.5, 1.0]
    c, calls, _ = client_with(monkeypatch, [requests.ConnectionError()], max_retries=1)
    with pytest.raises(ApiError) as e:
        c.get_json("/p")
    assert e.value.status is None and len(calls) == 2


@pytest.mark.parametrize("status", [401, 404, 400])
def test_no_retry_on_other_status(monkeypatch, status):
    c, calls, sleeps = client_with(monkeypatch, [Resp(status)])
    with pytest.raises(ApiError) as e:
        c.get_json("/p")
    assert e.value.status == status and len(calls) == 1 and sleeps == []


def test_rates_fallback_cache_usd(monkeypatch):
    c, calls, _ = client_with(monkeypatch, [Resp(404), Resp(404), Resp(200, {"rates": {"UZS": 12000.0}})])
    day = dt.date(2026, 12, 6)
    assert c.get_rate(day, "UZS") == 12000.0 and len(calls) == 3
    assert calls[-1][1] == {"date": "2026-12-04"}
    assert c.get_rates(day) and c.get_rate(day, "UZS") == 12000.0 and len(calls) == 3   # cached
    assert c.get_rate(day, "USD") == 1.0 and len(calls) == 3
    c, calls, _ = client_with(monkeypatch, [Resp(404)])
    with pytest.raises(ApiError):
        c.get_rates(day)
    assert len(calls) == 8


def test_customers_pagination(monkeypatch):
    pages = [Resp(200, {"items": [1, 2], "page": 1, "next_page": 2}), Resp(200, {"items": [3], "page": 2, "next_page": None})]
    c, calls, _ = client_with(monkeypatch, pages)
    assert c.get_all_customers() == [1, 2, 3] and [x[1] for x in calls] == [{"page": 1}, {"page": 2}]


# ---------------------------------------------------------------- T8
def test_carrier_report():
    rows = [raw_row(shipment_id=i, carrier_code=c, cost=cost, currency=cur, status=s, promised_date=p)
            for i, c, cost, cur, s, p in [("A", "SWF", "100", "USD", "delivered", "2026-11-04"),
                                          ("B", "SWF", "24 000", "UZS", "delivered", "2026-11-03"),
                                          ("C", "SWF", "50", "USD", "created", ""),
                                          ("D", "SWF", "999", "USD", "cancelled", "")]]
    clean, _ = clean_shipments(make_raw(*rows), CARRIERS, CITIES)
    t = lambda s: dt.datetime.fromisoformat(s)
    events = pd.DataFrame([("1", "A", "delivered", t("2026-11-04 10:00")), ("2", "B", "delivered", t("2026-11-04 10:00")),
                           ("3", "D", "delivered", t("2026-11-04 10:00"))], columns=["event_id", "shipment_id", "type", "ts"])
    m = delivery_metrics(clean, events)
    rep = carrier_report(clean, m, CARRIERS, lambda d, cur: 1.0 if cur == "USD" else 12000.0)
    assert rep.carrier_code.tolist() == ["ORZ", "SWF"]
    orz, swf = rep.iloc[0], rep.iloc[1]
    assert (orz.shipments, orz.delivered, orz.on_time_rate, orz.avg_transit_hours, orz.revenue_usd) == (0, 0, None, None, 0.0)
    assert (swf.shipments, swf.delivered, swf.on_time_rate, swf.avg_transit_hours) == (3, 2, 0.5, 24.0)
    assert swf.revenue_usd == 152.0
