#!/usr/bin/env bash
# Shows both bugs by hand, and shows that the safe versions do not have them.
# Run this after "docker compose up" has started the shop.

URL="http://localhost:8000"
PAYMENT='{"event_id": "evt_1", "customer": "alice", "amount": 50}'
BUYER='{"customer": "someone"}'

post() {
  curl -s -X POST "$URL$1" -H "Content-Type: application/json" -d "$2" > /dev/null
}

state() {
  curl -s "$URL/admin/state"
  echo
}

echo "=== Bug 1: the same payment message sent twice ==="

post /admin/reset '{}'
post /buggy/webhooks/payment "$PAYMENT"
post /buggy/webhooks/payment "$PAYMENT"
echo -n "BUGGY version (should be 1 order): "
state

post /admin/reset '{}'
post /safe/webhooks/payment "$PAYMENT"
post /safe/webhooks/payment "$PAYMENT"
echo -n "SAFE version  (should be 1 order): "
state

echo
echo "=== Bug 2: ten people buy the one ticket at the same moment ==="

post /admin/reset '{}'
for i in $(seq 1 10); do post /buggy/tickets/buy "$BUYER" & done
wait
echo -n "BUGGY version (should be 1 ticket sold): "
state

post /admin/reset '{}'
for i in $(seq 1 10); do post /safe/tickets/buy "$BUYER" & done
wait
echo -n "SAFE version  (should be 1 ticket sold): "
state
