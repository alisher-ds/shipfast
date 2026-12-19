from __future__ import annotations

import datetime as dt
import time

import requests

RETRY_STATUSES = {429, 500, 502, 503, 504}


class ApiError(Exception):
    def __init__(self, status, message=""):
        super().__init__(f"API error {status}: {message}")
        self.status = status


class ApiClient:
    def __init__(self, base_url, api_key, timeout=2.0, max_retries=4, backoff=0.5, sleep=time.sleep):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self.sleep = sleep
        self.session = requests.Session()
        self.session.headers.update({"X-API-Key": api_key})
        self._rates_cache: dict[dt.date, dict] = {}

    def get_json(self, path, params=None):
        url = f"{self.base_url}{path if path.startswith('/') else '/' + path}"

        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError) as exc:
                if attempt == self.max_retries:
                    raise ApiError(None, str(exc)) from exc
                self.sleep(self.backoff * (2 ** attempt))
                continue

            if resp.status_code == 200:
                return resp.json()

            if resp.status_code in RETRY_STATUSES:
                if attempt == self.max_retries:
                    raise ApiError(resp.status_code, resp.text)
                retry_after = resp.headers.get("Retry-After")
                wait = self.backoff * (2 ** attempt)
                if retry_after is not None:
                    try:
                        wait = float(retry_after)
                    except ValueError:
                        pass
                self.sleep(wait)
                continue

            raise ApiError(resp.status_code, resp.text)

        raise ApiError(None, "request failed")

    def get_rates(self, day: dt.date) -> dict:
        if isinstance(day, dt.datetime):
            day = day.date()
        if day in self._rates_cache:
            return self._rates_cache[day]

        for offset in range(8):
            probe = day - dt.timedelta(days=offset)
            if probe in self._rates_cache:
                self._rates_cache[day] = self._rates_cache[probe]
                return self._rates_cache[day]

            try:
                body = self.get_json("/rates", params={"date": probe.isoformat()})
            except ApiError as exc:
                if exc.status == 404:
                    continue
                raise

            rates = body["rates"]
            self._rates_cache[probe] = rates
            self._rates_cache[day] = rates
            return rates

        raise ApiError(404, f"no rates found within 7 days of {day.isoformat()}")

    def get_rate(self, day: dt.date, currency: str) -> float:
        code = currency.strip().upper()
        if code == "USD":
            return 1.0
        rates = self.get_rates(day)
        return float(rates[code])

    def get_all_customers(self) -> list:
        customers: list = []
        page = 1
        while page is not None:
            body = self.get_json("/customers", params={"page": page})
            customers.extend(body["items"])
            page = body.get("next_page")
        return customers
