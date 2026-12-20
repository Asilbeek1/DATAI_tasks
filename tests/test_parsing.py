import datetime as dt
from decimal import Decimal

import pytest

from shipfast.parsing import normalize_phone, parse_amount, parse_date, parse_datetime, parse_weight

D = Decimal


@pytest.mark.parametrize("raw,expected", [
    ("125 000", D("125000.00")), ("1,250.50", D("1250.50")), ("1.250,50", D("1250.50")),
    ("$12.50", D("12.50")), ("98 000 so'm", D("98000.00")), ("12,50", D("12.50")), ("12,5", D("12.50")),
    ("125,000", D("125000.00")), ("1.250.000", D("1250000.00")), ("1,250,000.5", D("1250000.50")),
    ("1\u00a0250\u202f000 UZS", D("1250000.00")), ("-12.50", D("-12.50")), ("0", D("0.00")),
    (1250, D("1250.00")), (D("12.5"), D("12.50")), ("1234,5", D("1234.50")),
    ("-", None), ("n/a", None), ("NA", None), (" null ", None), ("None", None), ("", None), (None, None),
])
def test_amount_ok(raw, expected):
    result = parse_amount(raw)
    assert result == expected
    if expected is not None:
        assert result.as_tuple().exponent == -2


@pytest.mark.parametrize("raw", ["1.2345", "12,345.678", "1,25.0", "12.50.00", "1250,000", "abc", "12 USD x",
                                 "$", "1,2,3", "12.", ".50", "1.250,5,0", "--5", "+5", D("1.234"), 1.5, True])
def test_amount_bad(raw):
    with pytest.raises(ValueError):
        parse_amount(raw)


def test_datetime_formats():
    t = dt.datetime(2026, 11, 3, 14, 22, 5)
    assert parse_datetime("2026-11-03 14:22:05") == t
    assert parse_datetime("2026-11-03T14:22:05") == t
    assert parse_datetime(" 2026-11-03 14:22 ") == dt.datetime(2026, 11, 3, 14, 22)
    assert parse_datetime("03.11.2026 14:22:05") == t
    assert parse_datetime("11/03/2026 14:22:05") == t
    assert parse_datetime("2026-11-03T09:22:05Z") == t
    assert parse_datetime("2026-11-03T12:22:05+03:00") == t
    assert parse_datetime("2026-11-03T14:22:05+05:00") == t
    assert parse_datetime("2026-11-03T10:22:05-01:00") == dt.datetime(2026, 11, 3, 16, 22, 5)
    assert parse_datetime(None) is None and parse_datetime("  ") is None
    assert parse_datetime("2026-11-03T09:22:05Z").tzinfo is None


def test_datetime_epoch_exact():
    # 1_700_000_000 s = 2023-11-14 22:13:20 UTC -> 2023-11-15 03:13:20 Tashkent
    assert parse_datetime("1700000000") == dt.datetime(2023, 11, 15, 3, 13, 20)


@pytest.mark.parametrize("raw", ["31.11.2026 10:00", "2026-11-03", "03.11.2026", "13/45/2026 10:00",
                                 "2026-11-03 25:00", "garbage", "12345678", "2026-11-03T10:00:00+25:00"])
def test_datetime_bad(raw):
    with pytest.raises(ValueError):
        parse_datetime(raw)


def test_date():
    assert parse_date("2026-11-05") == dt.date(2026, 11, 5)
    assert parse_date("05.11.2026") == dt.date(2026, 11, 5)
    assert parse_date("11/05/2026") == dt.date(2026, 11, 5)
    assert parse_date("") is None and parse_date(None) is None
    for bad in ["2026-02-30", "5.11.2026", "2026-11-05 10:00", "x"]:
        with pytest.raises(ValueError):
            parse_date(bad)


def test_weight():
    assert parse_weight("1.5") == 1.5 and parse_weight("1,5") == 1.5
    assert parse_weight("2.25 kg") == 2.25 and parse_weight("0.7KG") == 0.7
    assert parse_weight("1500g") == 1.5 and parse_weight("1234 G") == 1.234
    assert parse_weight("") is None and parse_weight(None) is None
    for bad in ["abc", "1.2.3", "5 lb", "kg"]:
        with pytest.raises(ValueError):
            parse_weight(bad)


def test_phone():
    assert normalize_phone("+998 90 123 45 67") == "+998901234567"
    assert normalize_phone("90-123-45-67") == "+998901234567"
    assert normalize_phone("8 90 123-45-67") == "+998901234567"
    assert normalize_phone("(93) 883 1834") == "+998938831834"
    for bad in ["n/a", "", None, "12345", "+7 912 345 67 89"]:
        assert normalize_phone(bad) is None
