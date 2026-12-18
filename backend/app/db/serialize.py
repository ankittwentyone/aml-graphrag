from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import asyncpg


def jsonable(row: asyncpg.Record) -> dict:
    out: dict = {}
    for key, value in dict(row).items():
        if isinstance(value, datetime | date):
            out[key] = value.isoformat()
        elif isinstance(value, UUID):
            out[key] = str(value)
        elif isinstance(value, Decimal):
            out[key] = format(value, "f")
        else:
            out[key] = value
    return out
