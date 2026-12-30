"""Database helpers for the victim shop.

Everything here is plain SQL so it is easy to see exactly what the
database is asked to do.
"""

import os
import time

import psycopg

# Where the database lives. docker-compose sets this for us.
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://shop:shop@localhost:5432/shop"
)

# How many tickets exist when the shop is reset.
STARTING_TICKETS = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id         SERIAL PRIMARY KEY,
    event_id   TEXT NOT NULL,
    customer   TEXT NOT NULL,
    amount     INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Remembers which payment messages we already handled (used by the safe version).
CREATE TABLE IF NOT EXISTS processed_events (
    event_id   TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS tickets (
    id         INTEGER PRIMARY KEY,
    remaining  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS purchases (
    id         SERIAL PRIMARY KEY,
    customer   TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def connect():
    """Open a new connection to the database."""
    return psycopg.connect(DATABASE_URL)


def wait_for_database(attempts: int = 30):
    """The database takes a few seconds to start. Keep trying until it answers."""
    for _ in range(attempts):
        try:
            with connect():
                return
        except psycopg.OperationalError:
            time.sleep(1)
    raise RuntimeError("Database did not start in time")


def create_tables():
    with connect() as conn:
        conn.execute(SCHEMA)


def reset():
    """Empty every table and put the tickets back. Used before each test."""
    with connect() as conn:
        conn.execute(
            "TRUNCATE orders, processed_events, purchases RESTART IDENTITY"
        )
        conn.execute("DELETE FROM tickets")
        conn.execute(
            "INSERT INTO tickets (id, remaining) VALUES (1, %s)",
            (STARTING_TICKETS,),
        )


def state() -> dict:
    """A small summary of what is in the database right now."""
    with connect() as conn:
        orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        purchases = conn.execute("SELECT COUNT(*) FROM purchases").fetchone()[0]
        remaining = conn.execute(
            "SELECT remaining FROM tickets WHERE id = 1"
        ).fetchone()[0]
    return {
        "orders": orders,
        "tickets_sold": purchases,
        "tickets_remaining": remaining,
    }
