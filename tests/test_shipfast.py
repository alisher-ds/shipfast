from __future__ import annotations

import datetime as dt
import json
import threading
from decimal import Decimal

import pandas as pd
import pytest

from mock_api.server import make_server
from shipfast.api import ApiClient, ApiError
from shipfast.cleaning import clean_shipments
from shipfast.events import delivery_metrics, read_events
from shipfast.main import main
from shipfast.parsing import (
    normalize_phone,
    parse_amount,
    parse_date,
    parse_datetime,
    parse_weight,
)
from shipfast.report import carrier_report


def test_parse_amount_valid():
    assert parse_amount(None) is None
    assert parse_amount("") is None
    assert parse_amount("   ") is None
    assert parse_amount("-") is None
    assert parse_amount("n/a") is None
    assert parse_amount("NULL") is None
    assert parse_amount("None") is None

    assert parse_amount("125 000") == Decimal("125000.00")
    assert parse_amount("125\u00a0000\u202fso'm") == Decimal("125000.00")
    assert parse_amount("1,250.50") == Decimal("1250.50")
    assert parse_amount("1.250,50") == Decimal("1250.50")
    assert parse_amount("$12.50") == Decimal("12.50")
    assert parse_amount("98 000 so'm") == Decimal("98000.00")
    assert parse_amount("12,5") == Decimal("12.50")
    assert parse_amount("1.250.000") == Decimal("1250000.00")
    assert parse_amount("-45.50 USD") == Decimal("-45.50")
    assert parse_amount(42) == Decimal("42.00")
    assert parse_amount(Decimal("9.5")) == Decimal("9.50")


@pytest.mark.parametrize(
    "bad",
    [
        "12.3456",
        "1234,567",
        "12,34,567",
        "1.234.56",
        "abc",
        "$",
        Decimal("1.234"),
        12.5,
        True,
    ],
)
def test_parse_amount_invalid(bad):
    with pytest.raises(ValueError):
        parse_amount(bad)


def test_parse_datetime_and_date():
    assert parse_datetime("") is None
    assert parse_datetime(None) is None
    assert parse_datetime("2026-11-03 14:22:05") == dt.datetime(2026, 11, 3, 14, 22, 5)
    assert parse_datetime("2026-11-03T14:22") == dt.datetime(2026, 11, 3, 14, 22)
    assert parse_datetime("03.11.2026 14:22") == dt.datetime(2026, 11, 3, 14, 22)
    assert parse_datetime("11/03/2026 14:22:10") == dt.datetime(2026, 11, 3, 14, 22, 10)
    assert parse_datetime("2026-11-03T09:22:05Z") == dt.datetime(2026, 11, 3, 14, 22, 5)
    assert parse_datetime("2026-11-03T12:22:05+03:00") == dt.datetime(2026, 11, 3, 14, 22, 5)

    # 2026-11-03 09:22:05 UTC -> 14:22:05 Tashkent
    epoch = int(dt.datetime(2026, 11, 3, 9, 22, 5, tzinfo=dt.timezone.utc).timestamp())
    assert parse_datetime(str(epoch)) == dt.datetime(2026, 11, 3, 14, 22, 5)

    for bad in ("2026-11-03", "31.11.2026 10:00", "not-a-date"):
        with pytest.raises(ValueError):
            parse_datetime(bad)

    assert parse_date("") is None
    assert parse_date("2026-11-05") == dt.date(2026, 11, 5)
    assert parse_date("05.11.2026") == dt.date(2026, 11, 5)
    assert parse_date("11/05/2026") == dt.date(2026, 11, 5)
    with pytest.raises(ValueError):
        parse_date("31.11.2026")


def test_parse_weight_and_phone():
    assert parse_weight("") is None
    assert parse_weight("1.5") == 1.5
    assert parse_weight("1,5") == 1.5
    assert parse_weight("2.25 kg") == 2.25
    assert parse_weight("1500g") == 1.5
    assert parse_weight("0.7KG") == 0.7
    with pytest.raises(ValueError):
        parse_weight("2 lb")

    assert normalize_phone("+998 90 123 45 67") == "+998901234567"
    assert normalize_phone("90-123-45-67") == "+998901234567"
    assert normalize_phone("8 90 123-45-67") == "+998901234567"
    assert normalize_phone("n/a") is None
    assert normalize_phone("12345") is None


def test_clean_shipments_rules():
    carriers = [
        {"code": "SWF", "name": "Swift", "active": True},
        {"code": "BRQ", "name": "Barq", "active": False},
    ]
    cities = {"Tashkent": ["toshkent", "ташкент"], "Bukhara": ["buxoro"]}

    raw = pd.DataFrame(
        [
            # row 1: missing id
            {
                "shipment_id": "  ",
                "customer_phone": "",
                "carrier_code": "SWF",
                "origin_city": "Tashkent",
                "dest_city": "Bukhara",
                "created_at": "2026-11-01 10:00",
                "promised_date": "",
                "weight_kg": "1",
                "cost": "10",
                "currency": "USD",
                "status": "created",
                "updated_at": "2026-11-01 10:00:00",
            },
            # row 2: older version of SF-1 (valid)
            {
                "shipment_id": "SF-1",
                "customer_phone": "901234567",
                "carrier_code": "BRQ",
                "origin_city": "ташкент",
                "dest_city": "buxoro",
                "created_at": "2026-11-01 10:00",
                "promised_date": "2026-11-03",
                "weight_kg": "1500g",
                "cost": "$10.00",
                "currency": "usd",
                "status": "Canceled",
                "updated_at": "2026-11-01 10:00:00",
            },
            # row 3: same updated_at as row 2 -> later row wins
            {
                "shipment_id": "SF-1",
                "customer_phone": "invalid",
                "carrier_code": "brq",
                "origin_city": "toshkent",
                "dest_city": "Bukhara",
                "created_at": "2026-11-01 10:00",
                "promised_date": "",
                "weight_kg": "2 kg",
                "cost": "25.00",
                "currency": " USD ",
                "status": "IN-TRANSIT",
                "updated_at": "2026-11-01 10:00:00",
            },
            # row 4: latest version invalid -> rejects even if earlier was valid
            {
                "shipment_id": "SF-2",
                "customer_phone": "",
                "carrier_code": "SWF",
                "origin_city": "Tashkent",
                "dest_city": "Bukhara",
                "created_at": "2026-11-01 10:00",
                "promised_date": "",
                "weight_kg": "1",
                "cost": "10",
                "currency": "USD",
                "status": "created",
                "updated_at": "2026-11-01 10:00:00",
            },
            # row 5: invalid weight AND invalid cost -> BAD_WEIGHT wins by priority
            {
                "shipment_id": "SF-2",
                "customer_phone": "",
                "carrier_code": "SWF",
                "origin_city": "Tashkent",
                "dest_city": "Bukhara",
                "created_at": "2026-11-01 10:00",
                "promised_date": "",
                "weight_kg": "0",
                "cost": "-5",
                "currency": "USD",
                "status": "created",
                "updated_at": "2026-11-02 10:00:00",
            },
        ]
    )

    clean, rejects = clean_shipments(raw, carriers, cities)
    assert list(clean["shipment_id"]) == ["SF-1"]
    assert clean.loc[0, "customer_phone"] is None
    assert clean.loc[0, "carrier_code"] == "BRQ"
    assert clean.loc[0, "origin_city"] == "Tashkent"
    assert clean.loc[0, "status"] == "in_transit"
    assert clean.loc[0, "weight_kg"] == 2.0

    assert list(rejects["row"]) == [1, 5]
    assert list(rejects["reason"]) == ["MISSING_ID", "BAD_WEIGHT"]


def test_events_and_delivery_metrics(tmp_path):
    (tmp_path / "ignore.txt").write_text("not jsonl", encoding="utf-8")
    (tmp_path / "2026-11-01.jsonl").write_text(
        "\n".join(
            [
                "",
                "not json",
                "[1, 2, 3]",
                json.dumps({"event_id": "E1", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-01T08:00:00+05:00"}),
                json.dumps({"event_id": "E2", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-01T12:00:00+05:00"}),
                json.dumps({"event_id": "E3", "shipment_id": "SF-2", "type": "delivered", "ts": "2026-11-02T10:00:00+05:00"}),
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "2026-11-02.jsonl").write_text(
        json.dumps({"event_id": "E2", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-02T12:00:00+05:00"}) + "\n",
        encoding="utf-8",
    )

    events, stats = read_events(tmp_path)
    assert stats == {"files": 2, "lines": 6, "bad_lines": 2, "duplicates": 1, "events": 3}

    clean = pd.DataFrame(
        [
            {
                "shipment_id": "SF-1",
                "status": "in_transit",
                "created_at": dt.datetime(2026, 11, 1, 10, 0),
                "promised_date": dt.date(2026, 11, 1),
            },
            {
                "shipment_id": "SF-2",
                "status": "cancelled",
                "created_at": dt.datetime(2026, 11, 1, 10, 0),
                "promised_date": dt.date(2026, 11, 5),
            },
        ]
    )
    m = delivery_metrics(clean, events)
    assert m.loc[0, "delivered_at"] == dt.datetime(2026, 11, 1, 12, 0)
    assert m.loc[0, "transit_hours"] == 2.0
    assert m.loc[0, "on_time"] is True
    assert pd.isna(m.loc[1, "delivered_at"])
    assert m.loc[1, "on_time"] is None


def test_api_client_retries_cache_and_errors():
    srv = make_server(port=0, key="secret", flaky=True, slow_seconds=0.25)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        slept = []
        client = ApiClient(
            f"http://127.0.0.1:{port}",
            "secret",
            timeout=0.1,
            max_retries=4,
            backoff=0.2,
            sleep=slept.append,
        )

        # USD does not call the API
        before = len(srv.state.log)
        assert client.get_rate(dt.date(2026, 11, 3), "USD") == 1.0
        assert len(srv.state.log) == before

        # Sunday 2026-11-08 falls back to Saturday 2026-11-07 and caches
        r1 = client.get_rates(dt.date(2026, 11, 8))
        calls_after_first = len(srv.state.log)
        r2 = client.get_rates(dt.date(2026, 11, 8))
        assert r1 == r2
        assert len(srv.state.log) == calls_after_first

        # Bad API key fails immediately without retrying
        bad_client = ApiClient(f"http://127.0.0.1:{port}", "wrong", sleep=slept.append)
        before_bad = len(srv.state.log)
        with pytest.raises(ApiError) as exc_info:
            bad_client.get_rates(dt.date(2026, 11, 3))
        assert exc_info.value.status == 401
        assert len(srv.state.log) == before_bad + 1
    finally:
        srv.shutdown()


def test_carrier_report_excludes_cancelled_and_keeps_empty():
    carriers = [
        {"code": "A1", "name": "Alpha"},
        {"code": "B2", "name": "Beta"},
    ]
    clean = pd.DataFrame(
        [
            {
                "shipment_id": "S1",
                "carrier_code": "A1",
                "created_at": dt.datetime(2026, 11, 3, 10, 0),
                "cost": Decimal("100.00"),
                "currency": "USD",
                "status": "delivered",
            },
            {
                "shipment_id": "S2",
                "carrier_code": "A1",
                "created_at": dt.datetime(2026, 11, 3, 10, 0),
                "cost": Decimal("500.00"),
                "currency": "USD",
                "status": "cancelled",
            },
        ]
    )
    metrics = pd.DataFrame(
        [
            {"shipment_id": "S1", "delivered_at": dt.datetime(2026, 11, 4, 10, 0), "transit_hours": 24.0, "on_time": True},
            {"shipment_id": "S2", "delivered_at": None, "transit_hours": None, "on_time": None},
        ]
    )
    rep = carrier_report(clean, metrics, carriers, lambda d, c: 1.0)
    assert list(rep["carrier_code"]) == ["A1", "B2"]
    assert rep.loc[0, "shipments"] == 1
    assert rep.loc[0, "revenue_usd"] == 100.0
    assert rep.loc[1, "shipments"] == 0
    assert rep.loc[1, "revenue_usd"] == 0.0
