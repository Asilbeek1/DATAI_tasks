"""T1–T3: parsing helpers. Rules: TASKS.md and DATASET.md.

Every function returns a value, returns ``None`` for an empty input, or raises ``ValueError``.
None of them ever guesses.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from decimal import Decimal, InvalidOperation

TASHKENT = dt.timedelta(hours=5)  # UTC+5, no daylight saving

# --------------------------------------------------------------------------- money
_EMPTY_MONEY = {"", "-", "n/a", "na", "null", "none"}
_MONEY_TOKENS = re.compile(r"so'm|som|uzs|usd|kzt|\$", re.IGNORECASE)
_WS = re.compile(r"\s+")  # \s covers U+00A0, U+202F, U+2009
_CENTS = Decimal("0.01")


def _quantize_exact(d: Decimal) -> Decimal:
    """Decimal -> exactly 2 decimals; more than 2 significant decimals is an error."""
    if not d.is_finite():
        raise ValueError(f"not a finite amount: {d!r}")
    q = d.quantize(_CENTS)
    if q != d:
        raise ValueError(f"more than 2 decimals: {d!r}")
    return q if q != 0 else Decimal("0.00")  # no negative zero


def _grouped(int_part: str, sep: str) -> bool:
    """True if int_part is 1-3 digits followed by groups of exactly 3, joined by `sep`."""
    groups = int_part.split(sep)
    return (
        1 <= len(groups[0]) <= 3
        and groups[0].isdigit()
        and all(len(g) == 3 and g.isdigit() for g in groups[1:])
    )


def parse_amount(value) -> Decimal | None:
    """T1. A money string (or int/Decimal) -> Decimal with exactly 2 decimals, None if empty, ValueError if invalid."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"not an amount: {value!r}")
    if isinstance(value, int):
        return _quantize_exact(Decimal(value))
    if isinstance(value, Decimal):
        return _quantize_exact(value)
    if isinstance(value, float):
        if math.isnan(value):
            return None
        raise ValueError(f"floats are not accepted: {value!r}")
    if not isinstance(value, str):
        raise ValueError(f"not an amount: {value!r}")

    s = _WS.sub("", value)
    if s.lower() in _EMPTY_MONEY:
        return None
    s = _MONEY_TOKENS.sub("", s)

    negative = s.startswith("-")
    if negative:
        s = s[1:]
    if not s or not re.fullmatch(r"[0-9.,]+", s):
        raise ValueError(f"not an amount: {value!r}")

    dots, commas = s.count("."), s.count(",")
    frac = ""
    if dots and commas:
        # the separator that comes last is the decimal one, the other is the thousands one
        dec_sep = "." if s.rfind(".") > s.rfind(",") else ","
        thou_sep = "," if dec_sep == "." else "."
        if s.count(dec_sep) != 1:
            raise ValueError(f"not an amount: {value!r}")
        int_part, frac = s.split(dec_sep)
        if not _grouped(int_part, thou_sep) or not (1 <= len(frac) <= 2) or not frac.isdigit():
            raise ValueError(f"not an amount: {value!r}")
        int_digits = int_part.replace(thou_sep, "")
    elif dots or commas:
        sep = "." if dots else ","
        if s.count(sep) == 1:
            int_part, tail = s.split(sep)
            if not int_part.isdigit() or not tail.isdigit():
                raise ValueError(f"not an amount: {value!r}")
            if len(tail) <= 2:                      # 12,50  12,5  -> decimal separator
                int_digits, frac = int_part, tail
            elif len(tail) == 3:                    # 125,000      -> thousands separator
                if not _grouped(s, sep):
                    raise ValueError(f"not an amount: {value!r}")
                int_digits = int_part + tail
            else:
                raise ValueError(f"not an amount: {value!r}")
        else:                                       # 1.250.000    -> thousands separator
            if not _grouped(s, sep):
                raise ValueError(f"not an amount: {value!r}")
            int_digits = s.replace(sep, "")
    else:
        int_digits = s

    try:
        result = Decimal(f"{int_digits}.{frac}" if frac else int_digits)
    except InvalidOperation as exc:  # pragma: no cover - guarded by the checks above
        raise ValueError(f"not an amount: {value!r}") from exc
    if negative:
        result = -result
    return _quantize_exact(result)


# --------------------------------------------------------------------------- datetimes
_RE_ISO = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(Z|[+-]\d{2}:\d{2})?"
)
_RE_DOT = re.compile(r"(\d{2})\.(\d{2})\.(\d{4}) (\d{2}):(\d{2})(?::(\d{2}))?")
_RE_US = re.compile(r"(\d{2})/(\d{2})/(\d{4}) (\d{2}):(\d{2})(?::(\d{2}))?")
_RE_EPOCH = re.compile(r"\d{9,11}")
_EPOCH0 = dt.datetime(1970, 1, 1)


def _is_empty(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return isinstance(value, str) and not value.strip()


def parse_datetime(value) -> dt.datetime | None:
    """T2. Any supported timestamp -> NAIVE datetime in Tashkent local time (UTC+5). None if empty."""
    if _is_empty(value):
        return None
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            return value
        return value.astimezone(dt.timezone(TASHKENT)).replace(tzinfo=None)
    if isinstance(value, bool):
        raise ValueError(f"not a datetime: {value!r}")
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        raise ValueError(f"not a datetime: {value!r}")
    s = value.strip()

    try:
        if _RE_EPOCH.fullmatch(s):
            return _EPOCH0 + dt.timedelta(seconds=int(s)) + TASHKENT

        m = _RE_ISO.fullmatch(s)
        if m:
            y, mo, d, h, mi, sec, tz = m.groups()
            naive = dt.datetime(int(y), int(mo), int(d), int(h), int(mi), int(sec or 0))
            if tz is None:
                return naive
            if tz == "Z":
                return naive + TASHKENT
            sign = 1 if tz[0] == "+" else -1
            if int(tz[1:3]) > 23 or int(tz[4:6]) > 59:
                raise ValueError("bad offset")
            offset = dt.timedelta(hours=int(tz[1:3]), minutes=int(tz[4:6]))
            return naive - sign * offset + TASHKENT  # to UTC, then to Tashkent

        m = _RE_DOT.fullmatch(s)
        if m:
            d, mo, y, h, mi, sec = m.groups()
            return dt.datetime(int(y), int(mo), int(d), int(h), int(mi), int(sec or 0))

        m = _RE_US.fullmatch(s)
        if m:
            mo, d, y, h, mi, sec = m.groups()
            return dt.datetime(int(y), int(mo), int(d), int(h), int(mi), int(sec or 0))
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"not a valid datetime: {value!r}") from exc
    raise ValueError(f"unsupported datetime format: {value!r}")


_RE_DATE_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_RE_DATE_DOT = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")
_RE_DATE_US = re.compile(r"(\d{2})/(\d{2})/(\d{4})")


def parse_date(value) -> dt.date | None:
    """T2. YYYY-MM-DD, DD.MM.YYYY or MM/DD/YYYY -> date. None if empty."""
    if _is_empty(value):
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str):
        raise ValueError(f"not a date: {value!r}")
    s = value.strip()
    try:
        m = _RE_DATE_ISO.fullmatch(s)
        if m:
            y, mo, d = m.groups()
            return dt.date(int(y), int(mo), int(d))
        m = _RE_DATE_DOT.fullmatch(s)
        if m:
            d, mo, y = m.groups()
            return dt.date(int(y), int(mo), int(d))
        m = _RE_DATE_US.fullmatch(s)
        if m:
            mo, d, y = m.groups()
            return dt.date(int(y), int(mo), int(d))
    except ValueError as exc:
        raise ValueError(f"not a valid date: {value!r}") from exc
    raise ValueError(f"unsupported date format: {value!r}")


# --------------------------------------------------------------------------- weight
_RE_WEIGHT = re.compile(r"(\d+(?:[.,]\d+)?)\s*(kg|g)?", re.IGNORECASE)


def parse_weight(value) -> float | None:
    """T3. '1.5', '1,5', '2.25 kg', '1500g' -> kilograms rounded to 3 decimals. None if empty."""
    if _is_empty(value):
        return None
    if isinstance(value, bool):
        raise ValueError(f"not a weight: {value!r}")
    if isinstance(value, (int, float, Decimal)):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"not a weight: {value!r}")
        return round(number, 3)
    if not isinstance(value, str):
        raise ValueError(f"not a weight: {value!r}")
    m = _RE_WEIGHT.fullmatch(value.strip())
    if not m:
        raise ValueError(f"not a weight: {value!r}")
    number = float(m.group(1).replace(",", "."))
    if (m.group(2) or "kg").lower() == "g":
        number /= 1000
    return round(number, 3)


# --------------------------------------------------------------------------- phone
def normalize_phone(value) -> str | None:
    """T3. Any Uzbek phone spelling -> '+998XXXXXXXXX', or None if it isn't a valid Uzbek number."""
    if not isinstance(value, str):
        return None
    digits = re.sub(r"[^0-9]", "", value)
    if len(digits) == 12 and digits.startswith("998"):
        return "+" + digits
    if len(digits) == 9:
        return "+998" + digits
    if len(digits) == 10 and digits.startswith("8"):
        return "+998" + digits[-9:]
    return None
