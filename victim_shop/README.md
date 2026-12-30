# Victim Shop

A tiny web shop with two bugs put in on purpose. It is the practice target
for the code tester.

| Bug | Buggy address | Safe address |
| --- | --- | --- |
| The same payment message arrives twice and creates two orders | `/buggy/webhooks/payment` | `/safe/webhooks/payment` |
| Many people buy the last ticket at the same moment and all succeed | `/buggy/tickets/buy` | `/safe/tickets/buy` |

## Run it

You need Docker Desktop open.

```bash
docker compose up --build
```

Wait until you see `Application startup complete`. The shop is then at
http://localhost:8000 and its test page is at http://localhost:8000/docs.

## See the bugs

In a second terminal window, in this folder:

```bash
./see_the_bugs.sh
```

Expected result:

```
=== Bug 1: the same payment message sent twice ===
BUGGY version (should be 1 order): {"orders":2, ...}
SAFE version  (should be 1 order): {"orders":1, ...}

=== Bug 2: ten people buy the one ticket at the same moment ===
BUGGY version (should be 1 ticket sold): {"tickets_sold":10,"tickets_remaining":-9, ...}
SAFE version  (should be 1 ticket sold): {"tickets_sold":1,"tickets_remaining":0, ...}
```

## Stop it

Press `Ctrl + C` in the first window, then:

```bash
docker compose down
```

## Files

- `app/main.py` — the shop: the buggy and safe versions of each action
- `app/db.py` — the database tables and helpers
- `docker-compose.yml` — starts the shop and its Postgres database together
- `Dockerfile` — how the shop is packed into a container
- `see_the_bugs.sh` — shows both bugs by hand
