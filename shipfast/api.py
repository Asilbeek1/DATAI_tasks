"""T7: client for the ShipFast partner API (mock_api/server.py)."""
from __future__ import annotations

import datetime as dt
import time

import requests

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_DAYS_BACK = 7


class ApiError(Exception):
    """Raised for API failures. `status` is the HTTP status code, or None for a timeout/connection error."""

    def __init__(self, status, message=""):
        super().__init__(f"API error {status}: {message}")
        self.status = status


def _retry_after(response) -> float | None:
    headers = getattr(response, "headers", None) or {}
    value = headers.get("Retry-After")
    if value is None:
        value = headers.get("retry-after")
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if seconds >= 0 else None


class ApiClient:
    def __init__(self, base_url, api_key, timeout=2.0, max_retries=4, backoff=0.5, sleep=time.sleep):
        """Keep every argument. Always wait with self.sleep (never time.sleep directly): tests replace it."""
        self.base_url = base_url
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self.sleep = sleep
        self._rates_cache: dict[dt.date, dict | None] = {}   # None = the API said 404 for that day

    def get_json(self, path, params=None):
        """GET base_url + path with retries. Returns the parsed JSON body."""
        url = self.base_url + path
        headers = {"X-API-Key": self.api_key}
        last_status = None
        for attempt in range(self.max_retries + 1):
            wait = None
            try:
                response = requests.get(url, headers=headers, params=params, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError):
                last_status = None
            except requests.RequestException as exc:
                raise ApiError(None, str(exc)) from exc
            else:
                status = response.status_code
                if status == 200:
                    try:
                        return response.json()
                    except ValueError as exc:
                        raise ApiError(status, "invalid JSON body") from exc
                if status not in RETRY_STATUSES:
                    raise ApiError(status, f"GET {path}")
                last_status = status
                wait = _retry_after(response)

            if attempt < self.max_retries:
                self.sleep(wait if wait is not None else self.backoff * 2 ** attempt)
        raise ApiError(last_status, f"GET {path} failed after {self.max_retries + 1} attempts")

    @staticmethod
    def _as_date(day) -> dt.date:
        return day.date() if isinstance(day, dt.datetime) else day

    def get_rates(self, day: dt.date) -> dict:
        """Rates for `day` (or the closest earlier day that has rates, at most 7 days back). Cached."""
        day = self._as_date(day)
        if self._rates_cache.get(day) is not None:
            return self._rates_cache[day]
        for back in range(MAX_DAYS_BACK + 1):
            d = day - dt.timedelta(days=back)
            if d in self._rates_cache and self._rates_cache[d] is None:
                continue                                   # already known to have no rates
            if self._rates_cache.get(d) is not None:
                rates = self._rates_cache[d]
            else:
                try:
                    rates = self.get_json("/rates", params={"date": d.isoformat()})["rates"]
                except ApiError as err:
                    if err.status == 404:
                        self._rates_cache[d] = None
                        continue
                    raise
                self._rates_cache[d] = rates
            self._rates_cache[day] = rates
            return rates
        raise ApiError(404, f"no rates for {day} or the {MAX_DAYS_BACK} days before it")

    def get_rate(self, day: dt.date, currency: str) -> float:
        """Units of `currency` per 1 USD on `day`. USD is always 1.0 (no request)."""
        code = str(currency).strip().upper()
        if code == "USD":
            return 1.0
        return float(self.get_rates(day)[code])

    def get_all_customers(self) -> list:
        """Every customer, following next_page until it is null."""
        customers: list = []
        page = 1
        seen = set()
        while page is not None and page not in seen:
            seen.add(page)
            data = self.get_json("/customers", params={"page": page})
            customers.extend(data["items"])
            page = data.get("next_page")
        return customers
