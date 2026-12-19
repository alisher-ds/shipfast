from __future__ import annotations

import pandas as pd
import psycopg

DDL = """
CREATE SCHEMA IF NOT EXISTS shipfast;
CREATE TABLE IF NOT EXISTS shipfast.shipments (
    shipment_id    text PRIMARY KEY,
    customer_phone text,
    carrier_code   text NOT NULL,
    origin_city    text NOT NULL,
    dest_city      text NOT NULL,
    created_at     timestamp NOT NULL,
    promised_date  date,
    weight_kg      numeric(10,3) NOT NULL,
    cost           numeric(14,2) NOT NULL,
    currency       char(3) NOT NULL,
    status         text NOT NULL,
    updated_at     timestamp NOT NULL
);
"""

UPSERT_SQL = """
INSERT INTO shipfast.shipments (
    shipment_id, customer_phone, carrier_code, origin_city, dest_city,
    created_at, promised_date, weight_kg, cost, currency, status, updated_at
) VALUES (
    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
)
ON CONFLICT (shipment_id) DO UPDATE SET
    customer_phone = EXCLUDED.customer_phone,
    carrier_code = EXCLUDED.carrier_code,
    origin_city = EXCLUDED.origin_city,
    dest_city = EXCLUDED.dest_city,
    created_at = EXCLUDED.created_at,
    promised_date = EXCLUDED.promised_date,
    weight_kg = EXCLUDED.weight_kg,
    cost = EXCLUDED.cost,
    currency = EXCLUDED.currency,
    status = EXCLUDED.status,
    updated_at = EXCLUDED.updated_at
WHERE EXCLUDED.updated_at > shipfast.shipments.updated_at
"""


def _clean_val(val):
    if val is None or pd.isna(val):
        return None
    if isinstance(val, pd.Timestamp):
        return val.to_pydatetime()
    return val


def load_shipments(clean, dsn: str) -> None:
    params = []
    if clean is not None and not clean.empty:
        for rec in clean.to_dict("records"):
            promised = _clean_val(rec["promised_date"])
            if hasattr(promised, "date") and hasattr(promised, "hour"):
                promised = promised.date()
            params.append(
                (
                    rec["shipment_id"],
                    _clean_val(rec["customer_phone"]),
                    rec["carrier_code"],
                    rec["origin_city"],
                    rec["dest_city"],
                    _clean_val(rec["created_at"]),
                    promised,
                    float(rec["weight_kg"]),
                    rec["cost"],
                    rec["currency"],
                    rec["status"],
                    _clean_val(rec["updated_at"]),
                )
            )

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(DDL)
            if params:
                cur.executemany(UPSERT_SQL, params)
        conn.commit()
