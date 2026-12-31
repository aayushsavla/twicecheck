"""Small rebuilt copies of real bugs from public projects.

Each case copies the code pattern of a real, fixed bug: a "buggy" address
with the pattern before the fix and a "fixed" address with the pattern
after it. These are rebuilt copies, not the original projects running.
See benchmark/README.md for the link to each real fix.
"""

import os
import time
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI
from psycopg.errors import UniqueViolation
from pydantic import BaseModel

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://bench:bench@localhost:5432/bench"
)


def connect():
    return psycopg.connect(DATABASE_URL)


SCHEMA = """
CREATE TABLE IF NOT EXISTS customer_meters (
    id SERIAL PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    meter_id INTEGER NOT NULL,
    UNIQUE (customer_id, meter_id)
);
"""


@asynccontextmanager
async def lifespan(app):
    for _ in range(60):
        try:
            with connect() as conn:
                conn.execute(SCHEMA)
            break
        except psycopg.OperationalError:
            time.sleep(1)
    yield


app = FastAPI(title="twicecheck benchmark", lifespan=lifespan)


# ----------------------------------------------------------------------
# Case 1: polarsource/polar #14016
# "Fix race condition in CustomerMeter creation (get_or_create)"
#
# The real code looked the row up with SELECT ... FOR UPDATE and, when it
# found none, inserted one. A lock cannot hold a row that does not exist
# yet, so two requests at the same moment both saw "no row" and both
# inserted. The second hit the unique rule and failed with a raw error.
# ----------------------------------------------------------------------


class MeterUse(BaseModel):
    customer_id: int
    meter_id: int


FIND_METER = (
    "SELECT id FROM customer_meters "
    "WHERE customer_id = %s AND meter_id = %s FOR UPDATE"
)
ADD_METER = (
    "INSERT INTO customer_meters (customer_id, meter_id) VALUES (%s, %s) RETURNING id"
)


@app.post("/polar-14016/buggy/customer-meter")
def polar_14016_buggy(use: MeterUse):
    with connect() as conn:
        row = conn.execute(FIND_METER, (use.customer_id, use.meter_id)).fetchone()
        if row is None:
            row = conn.execute(ADD_METER, (use.customer_id, use.meter_id)).fetchone()
        return {"customer_meter_id": row[0]}


@app.post("/polar-14016/fixed/customer-meter")
def polar_14016_fixed(use: MeterUse):
    with connect() as conn:
        row = conn.execute(FIND_METER, (use.customer_id, use.meter_id)).fetchone()
        if row is None:
            try:
                # The fix: try the insert inside a savepoint. If another
                # request won the race, undo just the insert and read the
                # row that request created.
                with conn.transaction():
                    row = conn.execute(
                        ADD_METER, (use.customer_id, use.meter_id)
                    ).fetchone()
            except UniqueViolation:
                row = conn.execute(
                    FIND_METER, (use.customer_id, use.meter_id)
                ).fetchone()
        return {"customer_meter_id": row[0]}
