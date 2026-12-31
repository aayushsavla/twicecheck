# twicecheck

Finds bugs that can't be seen by reading code: the ones that appear only
when the **same request arrives twice**, or when **several requests arrive
at the same moment**.

Examples of what it catches:

- A payment message is delivered twice and the customer gets two orders.
- Ten people buy the last ticket in the same second and all ten succeed.

It does not guess. It runs the app, causes the problem, and shows the proof.

## Example

```
[BUG FOUND] buy last ticket (buggy) (same moment test)
    Sending 10 copies at the same moment left a different result than sending them one by one (seen on try 1).
    App answered: 10 x 200
    table 'purchases': expected 1 row(s), found 10
    table 'tickets': same number of rows, different values
        expected row: {'id': '1', 'remaining': '0'}
        found row:    {'id': '1', 'remaining': '-9'}
    How to see it yourself:
      1. Start from a clean database.
      2. Run this command 10 times at the same moment ...
```

## How it works

For each request you list, twicecheck works out what the database *should*
look like by doing things the normal way, then does the risky thing and
compares.

| Test | Normal way | Risky way | Rule |
| --- | --- | --- | --- |
| Twice | send the request once | send it twice | the result must be the same |
| Same moment | send N copies one by one | send N copies together | timing must not change the result |
| Together | send two different requests one after the other, in both orders | send both at the same moment | the result must match one of the two orders |

Details that make this reliable:

- **Clean start every time.** Before each run the database is put back
  exactly as it was, including ID counters.
- **Noise is ignored automatically.** The normal run is done twice. Anything
  that differs between two identical runs (clock times, random IDs) is
  ignored, so it is never reported as a bug.
- **Timing bugs are retried.** The same-moment test runs several times and
  reports the first failure.
- **Your data is left alone.** When it finishes, the database is restored.

## Try it on the built-in example

The `victim_shop` folder holds a tiny shop with two bugs put in on purpose
and a correct version of each.

```bash
# 1. Start the shop (needs Docker Desktop open)
docker compose -f victim_shop/docker-compose.yml up -d --build

# 2. Install twicecheck
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev]"

# 3. Let it find the bugs by itself
twicecheck scan http://localhost:8000 \
  --database-url postgresql://shop:shop@localhost:5432/shop

# Or test a hand-written list of requests
twicecheck run examples/buggy.yml    # reports 2 bugs
twicecheck run examples/safe.yml     # reports no bugs

# 4. Stop the shop
docker compose -f victim_shop/docker-compose.yml down
```

## Use it on your own app

### Option 1: scan (no setup)

```bash
twicecheck scan http://localhost:8000 --database-url postgresql://user:password@localhost:5432/mydb
```

`scan` reads the description that FastAPI apps publish at `/openapi.json`,
then:

1. lists every action that could change data (POST, PUT, PATCH, DELETE);
2. makes up sample data of the right kind for each one;
3. sends each once, and keeps the ones the app accepts and that really
   change the database;
4. runs the same-moment test on all of them, and the twice test on the ones
   that should be safe to repeat (webhooks, PUT and DELETE, and requests
   that carry an event or idempotency ID);
5. pairs up different actions that change the same table and runs the
   together test on each pair (`--max-pairs` sets the limit, default 10).

If the app needs a login, pass the token with
`--header "Authorization: Bearer <token>"`.

It prints what it tested and what it skipped, with the reason. Add
`--write checks.yml` to save the list so you can replace the sample data
with real data.

### Option 2: a settings file (full control)

Write a settings file:

```yaml
base_url: http://localhost:8000
database_url: postgresql://user:password@localhost:5432/mydb

checks:
  - name: payment message
    request:
      method: POST
      path: /webhooks/payment
      json: {event_id: evt_1, amount: 50}
    twice: true          # this request must be safe to repeat
    same_moment: 10      # and safe when 10 arrive together

  - name: role change while ownership moves
    together:            # two different requests at the same moment
      - {method: POST, path: /members/role, json: {user_id: 2, role: member}}
      - {method: POST, path: /transfer-ownership, json: {from_user: 1, to_user: 2}}
```

Then run `twicecheck run my-settings.yml`.

Turn `twice` on only for requests that are *supposed* to be safe to repeat,
such as messages from payment or shipping services. Buying two tickets on
purpose is not a bug.

Exit codes: `0` all passed, `1` a bug was found, `2` the tool could not run.
Add `--markdown report.md` to also write the report for a pull request comment.

## Limits of this version

- Works with apps that use a Postgres database.
- Needs a test database where the user is a superuser (the default in the
  official Postgres Docker image). Never point it at a production database.
- A same-moment test also fails when more copies succeed together than
  succeed one by one (for example, a single-use token accepted twice), or
  when the app answers with server errors only under load.
- Self-numbered ID columns are left out of comparisons, because their
  values depend on arrival order.
- Only sees changes in the database (plus server errors under same-moment
  load). Emails sent, files written and calls
  to other services are not checked.
- `scan` uses made-up sample data. Actions that need real data (an existing
  order ID, a logged-in user) are skipped and reported; list those in a
  settings file.
- `scan` sends real write requests, including DELETE. Use it only against a
  test copy of the app.

## Planned next

1. Read a code change and test only the actions it touched.
2. Grow the [benchmark of real bugs](benchmark/README.md) (8 of 10 caught so far)
   and run the tool on more real projects
   ([first run](docs/real-project-run.md): found a signup race in the official
   FastAPI starter project).
3. A GitHub App that comments on pull requests.

## Development

```bash
pytest -q
```

The workflow in `.github/workflows/selftest.yml` runs on every push: the tool
must catch both planted bugs and must pass the safe versions.
