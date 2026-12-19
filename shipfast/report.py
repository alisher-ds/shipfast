from __future__ import annotations

import datetime as dt

import pandas as pd

REPORT_COLUMNS = [
    "carrier_code",
    "carrier_name",
    "shipments",
    "delivered",
    "on_time_rate",
    "avg_transit_hours",
    "revenue_usd",
]


def _to_date(val) -> dt.date:
    if isinstance(val, pd.Timestamp):
        return val.date()
    if isinstance(val, dt.datetime):
        return val.date()
    return val


def carrier_report(
    clean: pd.DataFrame,
    metrics: pd.DataFrame,
    carriers: list[dict],
    get_rate,
) -> pd.DataFrame:
    active = clean[clean["status"] != "cancelled"].copy()
    if not active.empty:
        merged = active.merge(metrics, on="shipment_id", how="left")
    else:
        merged = pd.DataFrame(columns=list(clean.columns) + ["delivered_at", "transit_hours", "on_time"])

    by_carrier = {code: grp for code, grp in merged.groupby("carrier_code")} if not merged.empty else {}

    rows: list[dict] = []
    for carrier in sorted(carriers, key=lambda c: c["code"].strip().upper()):
        code = carrier["code"].strip().upper()
        name = carrier["name"]
        grp = by_carrier.get(code)

        if grp is None or grp.empty:
            rows.append(
                {
                    "carrier_code": code,
                    "carrier_name": name,
                    "shipments": 0,
                    "delivered": 0,
                    "on_time_rate": None,
                    "avg_transit_hours": None,
                    "revenue_usd": 0.0,
                }
            )
            continue

        shipments_cnt = int(len(grp))
        delivered_mask = grp["delivered_at"].notna()
        delivered_cnt = int(delivered_mask.sum())

        on_time_vals = [v for v in grp["on_time"] if v is not None and not pd.isna(v)]
        if on_time_vals:
            on_time_rate = round(sum(1 for v in on_time_vals if bool(v)) / len(on_time_vals), 4)
        else:
            on_time_rate = None

        transit_vals = grp.loc[delivered_mask, "transit_hours"].dropna()
        if not transit_vals.empty:
            avg_transit = round(float(transit_vals.mean()), 2)
        else:
            avg_transit = None

        rev_total = 0.0
        for cost, created_at, currency in zip(grp["cost"], grp["created_at"], grp["currency"]):
            rate = get_rate(_to_date(created_at), currency)
            rev_total += float(cost) / float(rate)

        rows.append(
            {
                "carrier_code": code,
                "carrier_name": name,
                "shipments": shipments_cnt,
                "delivered": delivered_cnt,
                "on_time_rate": on_time_rate,
                "avg_transit_hours": avg_transit,
                "revenue_usd": round(rev_total, 2),
            }
        )

    return pd.DataFrame(rows, columns=REPORT_COLUMNS)
