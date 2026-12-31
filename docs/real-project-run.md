# Running twicecheck on a real project

The [benchmark](../benchmark/README.md) uses small rebuilt copies of bugs.
This page is the other kind of evidence: the tool pointed at a full, real
open-source project, with no knowledge of where a bug might be.

## The project

[fastapi/full-stack-fastapi-template](https://github.com/fastapi/full-stack-fastapi-template),
the official FastAPI starter project (FastAPI, SQLModel, Postgres). Tested
at commit `7578e89` (21 December 2026), backend only, run locally against
a local Postgres 16.

## The command

```bash
twicecheck scan http://localhost:8002 \
  --openapi /api/v1/openapi.json \
  --database-url postgresql://postgres:<password>@localhost:5432/app \
  --header "Authorization: Bearer <admin login token>" \
  --exclude "users/me$|users/\{user_id\}|login|private"
```

The `--exclude` pattern leaves out actions that would change or delete
the logged-in admin account, and the login actions themselves.

## What it did

- Found 10 actions that could change data.
- Tested 4 (three single actions and one pair).
- Skipped 7 with a reason. Five need real data the tool cannot make up
  (an existing item ID, a valid reset token, the current password). Two
  did not change the database.

## What it found

| Check | Result |
|---|---|
| `POST /api/v1/items/`, 10 at the same moment | Pass |
| `POST /api/v1/users/`, 10 at the same moment | **Server error on 9 of 10** |
| `POST /api/v1/users/signup`, 10 at the same moment | **Server error on 9 of 10** |
| `POST /api/v1/users/` and `POST /api/v1/users/signup` together | **Server error on 1 of 2** |

All three findings have one cause. Both actions check whether the email
is already taken and then insert the user:

```python
user = crud.get_user_by_email(session=session, email=user_in.email)
if user:
    raise HTTPException(status_code=400, detail="The user with this email already exists in the system.")
user = crud.create_user(session=session, user_create=user_in)
```

Requests for the same email at the same moment all pass the check. The
database's unique rule on `email` then stops every insert but one, and
the losing requests fail with a raw `IntegrityError` (HTTP 500), where
one-by-one requests get the intended "already exists" answer (HTTP 400).
The server log confirmed this: `duplicate key value violates unique
constraint "ix_user_email"`.

## How serious is it

Low. No bad data is stored, because the unique rule holds. The effect is
a wrong answer (500 where 400 was meant) for someone who signs up twice
at the same moment, for example by double-clicking. It is the same
pattern as benchmark case 1 (polarsource/polar #14016), which Polar
treated as worth fixing.

Not checked: whether the project's maintainers already know about this.

## What this run shows, and what it does not

- The tool ran against a real project it was not written for, and found
  a real check-then-insert race without being told where to look.
- It left the project's database exactly as it found it.
- Half the actions were skipped because made-up data was not enough. To
  cover those, list them in a settings file with real IDs.
- One project is one data point.
