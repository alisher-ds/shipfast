from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation

TASHKENT_TZ = dt.timezone(dt.timedelta(hours=5))

EMPTY_MONEY_TOKENS = {"", "-", "n/a", "na", "null", "none"}

CURRENCY_RE = re.compile(r"(?:so'm|som|uzs|usd|kzt|\$)", re.IGNORECASE)
SPACE_RE = re.compile(r"[\s\u00a0\u202f\u2009]+")
EPOCH_RE = re.compile(r"^\d{9,11}$")
TZ_OFFSET_RE = re.compile(r"([+-])(\d{2}):?(\d{2})$")
WEIGHT_RE = re.compile(r"^(-?\d+(?:[.,]\d+)?)\s*(kg|g)?$", re.IGNORECASE)

DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
)

DATE_FORMATS = (
    "%Y-%m-%d",
    "%d.%m.%Y",
    "%m/%d/%Y",
)


def _valid_thousands(groups: list[str]) -> bool:
    if not groups or not (1 <= len(groups[0]) <= 3) or not groups[0].isdigit():
        return False
    return all(len(g) == 3 and g.isdigit() for g in groups[1:])


def parse_amount(value) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"invalid amount: {value!r}")
    if isinstance(value, int):
        return Decimal(value).quantize(Decimal("0.01"))
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"invalid amount: {value!r}")
        q = value.quantize(Decimal("0.01"))
        if q != value:
            raise ValueError(f"too many decimals: {value!r}")
        return q
    if not isinstance(value, str):
        raise ValueError(f"unsupported amount type: {type(value).__name__}")

    raw = value.strip()
    if raw.lower() in EMPTY_MONEY_TOKENS:
        return None

    cleaned = SPACE_RE.sub("", raw)
    cleaned = CURRENCY_RE.sub("", cleaned)
    if not cleaned:
        raise ValueError(f"invalid amount: {value!r}")

    negative = False
    if cleaned.startswith("-"):
        negative = True
        cleaned = cleaned[1:]

    if not cleaned or not re.fullmatch(r"[0-9.,]+", cleaned):
        raise ValueError(f"invalid amount: {value!r}")

    has_dot = "." in cleaned
    has_comma = "," in cleaned

    if has_dot and has_comma:
        last_dot = cleaned.rfind(".")
        last_comma = cleaned.rfind(",")
        dec_sep, thou_sep = (".", ",") if last_dot > last_comma else (",", ".")

        if cleaned.count(dec_sep) != 1:
            raise ValueError(f"invalid separators: {value!r}")

        int_part, frac_part = cleaned.split(dec_sep)
        if not (1 <= len(frac_part) <= 2) or not frac_part.isdigit():
            raise ValueError(f"invalid decimals: {value!r}")
        if thou_sep in frac_part:
            raise ValueError(f"invalid separators: {value!r}")

        groups = int_part.split(thou_sep)
        if not _valid_thousands(groups):
            raise ValueError(f"invalid thousands grouping: {value!r}")
        normalized = "".join(groups) + "." + frac_part

    elif has_dot or has_comma:
        sep = "." if has_dot else ","
        parts = cleaned.split(sep)

        if len(parts) == 2:
            left, right = parts
            if not left or not right or not left.isdigit() or not right.isdigit():
                raise ValueError(f"invalid amount: {value!r}")
            if len(right) in (1, 2):
                normalized = f"{left}.{right}"
            elif len(right) == 3:
                if not _valid_thousands(parts):
                    raise ValueError(f"invalid thousands grouping: {value!r}")
                normalized = "".join(parts)
            else:
                raise ValueError(f"invalid decimals: {value!r}")
        else:
            if not _valid_thousands(parts):
                raise ValueError(f"invalid thousands grouping: {value!r}")
            normalized = "".join(parts)
    else:
        normalized = cleaned

    try:
        result = Decimal(normalized)
    except InvalidOperation as exc:
        raise ValueError(f"invalid amount: {value!r}") from exc

    if negative:
        result = -result
    return result.quantize(Decimal("0.01"))


def parse_datetime(value) -> dt.datetime | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None:
            return value.astimezone(TASHKENT_TZ).replace(tzinfo=None)
        return value
    if isinstance(value, bool):
        raise ValueError(f"invalid datetime: {value!r}")
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        raise ValueError(f"invalid datetime: {value!r}")

    s = value.strip()
    if not s:
        return None

    if EPOCH_RE.fullmatch(s):
        return (
            dt.datetime.fromtimestamp(int(s), tz=dt.timezone.utc)
            .astimezone(TASHKENT_TZ)
            .replace(tzinfo=None)
        )

    src_tz = None
    core = s
    if core.endswith(("Z", "z")):
        src_tz = dt.timezone.utc
        core = core[:-1]
    else:
        m = TZ_OFFSET_RE.search(core)
        if m:
            sign = 1 if m.group(1) == "+" else -1
            hours = int(m.group(2))
            minutes = int(m.group(3))
            if hours > 23 or minutes > 59:
                raise ValueError(f"invalid timezone offset: {value!r}")
            src_tz = dt.timezone(dt.timedelta(hours=sign * hours, minutes=sign * minutes))
            core = core[: m.start()]

    parsed = None
    for fmt in DATETIME_FORMATS:
        try:
            parsed = dt.datetime.strptime(core, fmt)
            break
        except ValueError:
            continue

    if parsed is None:
        raise ValueError(f"invalid datetime: {value!r}")

    if src_tz is not None:
        return parsed.replace(tzinfo=src_tz).astimezone(TASHKENT_TZ).replace(tzinfo=None)
    return parsed


def parse_date(value) -> dt.date | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        raise ValueError(f"expected date, got datetime: {value!r}")
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str):
        raise ValueError(f"invalid date: {value!r}")

    s = value.strip()
    if not s:
        return None

    for fmt in DATE_FORMATS:
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"invalid date: {value!r}")


def parse_weight(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"invalid weight: {value!r}")
    if isinstance(value, (int, float, Decimal)):
        return round(float(value), 3)
    if not isinstance(value, str):
        raise ValueError(f"invalid weight: {value!r}")

    s = value.strip()
    if not s:
        return None

    m = WEIGHT_RE.fullmatch(s)
    if not m:
        raise ValueError(f"invalid weight: {value!r}")

    num = float(m.group(1).replace(",", "."))
    unit = (m.group(2) or "kg").lower()
    if unit == "g":
        num /= 1000.0
    return round(num, 3)


def normalize_phone(value) -> str | None:
    if value is None:
        return None
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    if len(digits) == 12 and digits.startswith("998"):
        return f"+{digits}"
    if len(digits) == 9:
        return f"+998{digits}"
    if len(digits) == 10 and digits.startswith("8"):
        return f"+998{digits[1:]}"
    return None
