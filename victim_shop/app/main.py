"""The victim shop.

A tiny web shop with two bugs put in on purpose, and a correct version
of each. The code tester we build later must catch the buggy versions
and stay quiet on the safe ones.

Bug 1 (same message twice):  /buggy/webhooks/payment
Bug 2 (two at the same time): /buggy/tickets/buy
"""

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import BaseModel

from . import db

# Pretend the shop does some slow work (like calling a payment company)
# between checking the tickets and selling one. Real apps have gaps like
# this, and the gap is what lets two buyers slip through together.
SLOW_WORK_SECONDS = 0.05


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Runs once when the app starts.
    db.wait_for_database()
    db.create_tables()
    db.reset()
    yield


app = FastAPI(title="Victim Shop", lifespan=lifespan)


class PaymentEvent(BaseModel):
    event_id: str  # the payment company's ID for this message
    customer: str
    amount: int


class TicketRequest(BaseModel):
    customer: str


# ---------------------------------------------------------------------------
# Bug 1: the same payment message arrives twice
# ---------------------------------------------------------------------------


@app.post("/buggy/webhooks/payment")
def buggy_payment(event: PaymentEvent):
    """BUGGY: creates a new order every time, even for a repeated message."""
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO orders (event_id, customer, amount) VALUES (%s, %s, %s)",
            (event.event_id, event.customer, event.amount),
        )
    return {"status": "order created"}


@app.post("/safe/webhooks/payment")
def safe_payment(event: PaymentEvent):
    """SAFE: remembers each message ID and ignores a message it has seen."""
    with db.connect() as conn:
        # Try to write down the message ID. If it is already written down,
        # the database refuses and gives us back no row.
        first_time = conn.execute(
            "INSERT INTO processed_events (event_id) VALUES (%s) "
            "ON CONFLICT (event_id) DO NOTHING RETURNING event_id",
            (event.event_id,),
        ).fetchone()

        if first_time is None:
            return {"status": "already processed"}

        conn.execute(
            "INSERT INTO orders (event_id, customer, amount) VALUES (%s, %s, %s)",
            (event.event_id, event.customer, event.amount),
        )
    return {"status": "order created"}


# ---------------------------------------------------------------------------
# Bug 2: two people buy the last ticket at the same moment
# ---------------------------------------------------------------------------


@app.post("/buggy/tickets/buy")
def buggy_buy_ticket(request: TicketRequest):
    """BUGGY: checks first, sells later. Two buyers can both pass the check."""
    with db.connect() as conn:
        remaining = conn.execute(
            "SELECT remaining FROM tickets WHERE id = 1"
        ).fetchone()[0]

        if remaining <= 0:
            return {"status": "sold out"}

        time.sleep(SLOW_WORK_SECONDS)  # the gap between "check" and "sell"

        conn.execute("UPDATE tickets SET remaining = remaining - 1 WHERE id = 1")
        conn.execute(
            "INSERT INTO purchases (customer) VALUES (%s)", (request.customer,)
        )
    return {"status": "ticket bought"}


@app.post("/safe/tickets/buy")
def safe_buy_ticket(request: TicketRequest):
    """SAFE: check and sell happen in one database step, so nobody slips in."""
    with db.connect() as conn:
        sold = conn.execute(
            "UPDATE tickets SET remaining = remaining - 1 "
            "WHERE id = 1 AND remaining > 0 RETURNING remaining"
        ).fetchone()

        if sold is None:
            return {"status": "sold out"}

        time.sleep(SLOW_WORK_SECONDS)  # same slow work, but now it is harmless

        conn.execute(
            "INSERT INTO purchases (customer) VALUES (%s)", (request.customer,)
        )
    return {"status": "ticket bought"}


# ---------------------------------------------------------------------------
# Helpers for testing
# ---------------------------------------------------------------------------


@app.post("/admin/reset")
def reset():
    """Empty the shop and put one ticket back on sale."""
    db.reset()
    return db.state()


@app.get("/admin/state")
def state():
    """Show how many orders and ticket sales exist right now."""
    return db.state()
