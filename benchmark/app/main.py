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
from fastapi import FastAPI, HTTPException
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
CREATE TABLE IF NOT EXISTS members (
    id SERIAL PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    email TEXT NOT NULL,
    UNIQUE (customer_id, email)
);
CREATE TABLE IF NOT EXISTS customers (
    id SERIAL PRIMARY KEY,
    email TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS orders (
    id SERIAL PRIMARY KEY,
    cart_id INTEGER NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS cart_tax_lines (
    id SERIAL PRIMARY KEY,
    cart_id INTEGER NOT NULL,
    amount INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS org_members (
    user_id INTEGER PRIMARY KEY,
    role TEXT NOT NULL
);
"""

# Cart 1 starts with two tax lines and no order (used by the Medusa case).
SEED = """
INSERT INTO cart_tax_lines (cart_id, amount)
SELECT 1, amount FROM (VALUES (120), (80)) AS seed(amount)
WHERE NOT EXISTS (SELECT 1 FROM cart_tax_lines);

INSERT INTO org_members (user_id, role)
SELECT * FROM (VALUES (1, 'owner'), (2, 'admin')) AS seed(user_id, role)
WHERE NOT EXISTS (SELECT 1 FROM org_members);
"""


@asynccontextmanager
async def lifespan(app):
    for _ in range(60):
        try:
            with connect() as conn:
                conn.execute(SCHEMA)
                conn.execute(SEED)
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


# ----------------------------------------------------------------------
# Case 2: polarsource/polar #14370
# "guard against poisoned session in concurrent member creation race"
#
# The real code already expected to lose this race: it caught the unique
# rule error and looked the existing member up again. But the failed
# insert had left the database transaction broken, so that second lookup
# failed too. The fix runs the insert inside a savepoint.
# ----------------------------------------------------------------------


class NewMember(BaseModel):
    customer_id: int
    email: str


FIND_MEMBER = "SELECT id FROM members WHERE customer_id = %s AND email = %s"
ADD_MEMBER = "INSERT INTO members (customer_id, email) VALUES (%s, %s) RETURNING id"


@app.post("/polar-14370/buggy/members")
def polar_14370_buggy(member: NewMember):
    key = (member.customer_id, member.email)
    with connect() as conn:
        row = conn.execute(FIND_MEMBER, key).fetchone()
        if row is None:
            try:
                row = conn.execute(ADD_MEMBER, key).fetchone()
            except UniqueViolation:
                # Meant to recover, but the transaction is already broken.
                row = conn.execute(FIND_MEMBER, key).fetchone()
        return {"member_id": row[0]}


@app.post("/polar-14370/fixed/members")
def polar_14370_fixed(member: NewMember):
    key = (member.customer_id, member.email)
    with connect() as conn:
        row = conn.execute(FIND_MEMBER, key).fetchone()
        if row is None:
            try:
                with conn.transaction():  # the fix: a savepoint
                    row = conn.execute(ADD_MEMBER, key).fetchone()
            except UniqueViolation:
                row = conn.execute(FIND_MEMBER, key).fetchone()
        return {"member_id": row[0]}


# ----------------------------------------------------------------------
# Case 3: medusajs/medusa #2341
# "Race condition in cart completion strategy"
#
# When completing a cart failed, the error handler deleted the cart's tax
# lines. Two completions at the same moment: one creates the order, the
# other fails, and its error handler deleted the tax lines of a cart that
# now had an order. The fix only deletes them when no order exists.
# The failing request still gets an error after the fix.
# ----------------------------------------------------------------------


class CartComplete(BaseModel):
    cart_id: int


def _complete_cart(cart_id: int, check_for_order_before_cleanup: bool):
    try:
        with connect() as conn:
            row = conn.execute(
                "SELECT id FROM orders WHERE cart_id = %s", (cart_id,)
            ).fetchone()
            if row is None:
                row = conn.execute(
                    "INSERT INTO orders (cart_id) VALUES (%s) RETURNING id", (cart_id,)
                ).fetchone()
            return {"order_id": row[0]}
    except Exception:
        with connect() as conn:
            order_exists = False
            if check_for_order_before_cleanup:
                order_exists = (
                    conn.execute(
                        "SELECT 1 FROM orders WHERE cart_id = %s", (cart_id,)
                    ).fetchone()
                    is not None
                )
            if not order_exists:
                conn.execute("DELETE FROM cart_tax_lines WHERE cart_id = %s", (cart_id,))
        raise


@app.post("/medusa-2341/buggy/carts/complete")
def medusa_2341_buggy(cart: CartComplete):
    return _complete_cart(cart.cart_id, check_for_order_before_cleanup=False)


@app.post("/medusa-2341/fixed/carts/complete")
def medusa_2341_fixed(cart: CartComplete):
    return _complete_cart(cart.cart_id, check_for_order_before_cleanup=True)


# ----------------------------------------------------------------------
# Case 4: polarsource/polar #13429
# "flush new customer before charging card to prevent duplicate-email race"
#
# The new customer row was not written until after the card was charged.
# Two confirmations at the same moment both charged the card; then one
# failed on the unique email rule. The fix writes the row first, so the
# loser fails before any charge.
#
# The card charge happens at an outside payment company, not in the
# database. Here a simple in-memory list stands in for it.
# ----------------------------------------------------------------------

CHARGES: list[str] = []


class Confirm(BaseModel):
    email: str


FIND_CUSTOMER = "SELECT id FROM customers WHERE email = %s"
ADD_CUSTOMER = "INSERT INTO customers (email) VALUES (%s) RETURNING id"


@app.post("/polar-13429/buggy/checkout/confirm")
def polar_13429_buggy(confirm: Confirm):
    with connect() as conn:
        if conn.execute(FIND_CUSTOMER, (confirm.email,)).fetchone():
            return {"status": "already confirmed"}
        CHARGES.append(confirm.email)  # card charged first
        conn.execute(ADD_CUSTOMER, (confirm.email,))  # row written after
        return {"status": "confirmed"}


@app.post("/polar-13429/fixed/checkout/confirm")
def polar_13429_fixed(confirm: Confirm):
    with connect() as conn:
        if conn.execute(FIND_CUSTOMER, (confirm.email,)).fetchone():
            return {"status": "already confirmed"}
        conn.execute(ADD_CUSTOMER, (confirm.email,))  # the fix: row first
        CHARGES.append(confirm.email)
        return {"status": "confirmed"}


@app.get("/polar-13429/charges")
def polar_13429_charges():
    """How many times the card was charged (the tool cannot see this)."""
    return {"charges": len(CHARGES)}


# ----------------------------------------------------------------------
# Case 5: polarsource/polar #14199
# "prevent ownerless orgs in set_role x transfer_ownership race"
#
# Two DIFFERENT requests. "Set role" read the member's role, saw they were
# not the owner, and then wrote the new role without checking again.
# If "transfer ownership" made that member the owner in between, the write
# removed the new owner's role and the organisation had no owner.
# The fix only writes when the role is still the one that was read.
# ----------------------------------------------------------------------


class SetRole(BaseModel):
    user_id: int
    role: str


class Transfer(BaseModel):
    from_user: int
    to_user: int


def _set_role(change: SetRole, only_if_unchanged: bool):
    with connect() as conn:
        row = conn.execute(
            "SELECT role FROM org_members WHERE user_id = %s", (change.user_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "not a member")
        previous_role = row[0]
        if previous_role == "owner":
            raise HTTPException(400, "the owner role cannot be removed")

        if only_if_unchanged:
            updated = conn.execute(
                "UPDATE org_members SET role = %s WHERE user_id = %s AND role = %s",
                (change.role, change.user_id, previous_role),
            ).rowcount
            if updated == 0:
                raise HTTPException(409, "role was changed by another request")
        else:
            conn.execute(
                "UPDATE org_members SET role = %s WHERE user_id = %s",
                (change.role, change.user_id),
            )
        return {"user_id": change.user_id, "role": change.role}


@app.post("/polar-14199/buggy/members/role")
def polar_14199_buggy(change: SetRole):
    return _set_role(change, only_if_unchanged=False)


@app.post("/polar-14199/fixed/members/role")
def polar_14199_fixed(change: SetRole):
    return _set_role(change, only_if_unchanged=True)


@app.post("/polar-14199/transfer-ownership")
def polar_14199_transfer(transfer: Transfer):
    with connect() as conn:
        rows = dict(
            conn.execute(
                "SELECT user_id, role FROM org_members WHERE user_id IN (%s, %s) "
                "ORDER BY user_id FOR UPDATE",
                (transfer.from_user, transfer.to_user),
            ).fetchall()
        )
        if rows.get(transfer.from_user) != "owner":
            raise HTTPException(400, "only the owner can transfer ownership")
        conn.execute(
            "UPDATE org_members SET role = 'owner' WHERE user_id = %s",
            (transfer.to_user,),
        )
        conn.execute(
            "UPDATE org_members SET role = 'admin' WHERE user_id = %s",
            (transfer.from_user,),
        )
        return {"owner": transfer.to_user}
