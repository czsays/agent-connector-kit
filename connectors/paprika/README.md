# paprika-bridge

Minimal write-only Python client for Paprika Recipe Manager 3's cloud sync API.
Adds items to the user's grocery list. Designed to be imported by an agent
message handler ("text grocery items → list").

Status: **untested against live API.** Wire-field names are best-guess from local
DB inspection + community reverse-engineering (github.com/johnwbyrd/kappari);
if the first POST is rejected you'll need a mitmproxy capture against the iOS
app to lock the exact schema.

## Quick start

```bash
cd connectors/paprika
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# edit .env: set PAPRIKA_EMAIL and PAPRIKA_PASSWORD
set -a; source .env; set +a

./add_items.py "zz_api_test_milk_$(date +%s)"
```

Then on your Mac or iPhone, open Paprika and pull to refresh the grocery list.
A successful test shows the item appear in your grocery list.

## Module API

```python
import paprika

token = paprika.login(email, password)             # JWT, V1 login

# list_uid is required — see "List UID" below for how to find yours
paprika.add(token, ["milk", "eggs", "bread"], list_uid="YOUR_LIST_UID")

# Or build manually for finer control:
item = paprika.build_item("2 lbs ground beef", list_uid="YOUR_LIST_UID",
                          quantity="2 lbs", ingredient="ground beef")
paprika.push_items(token, [item])

paprika.notify(token)                              # optional: nudge other clients
```

All functions accept an optional `session=` for connection reuse.

## List UID

`DEFAULT_LIST_UID` in `paprika.py` is intentionally empty. Every Paprika account
has its own list UIDs. To find yours:

- **Mac:** inspect the local Core Data DB at
  `~/Library/Group Containers/72KVKW69K8.com.hindsightlabs.paprika.mac.v3/`
- **Intercept:** run mitmproxy against the iOS app and capture a sync GET — the
  response includes the list objects with their UIDs.

Pass `list_uid=` explicitly in all callers.

## Failure modes to expect on first run

1. **`login failed: HTTP 401`** — wrong credentials, or Paprika has tightened V1
   login. If V1 gates clients, you'll need to replay the iOS multipart-with-license
   flow, or capture a real session token from the Mac app and reuse it.
2. **`push failed: HTTP 400`** with a field error — wire schema is off. Run
   mitmproxy against the iOS app, add one item via the UI, diff the actual POST
   body against `build_item()`'s output.
3. **`push: {"result": true}` but item never appears** — endpoint accepted the
   call but the payload silently no-op'd (e.g. `sync_hash` malformed or
   `list_uid` not recognized). Same fix as #2.
4. **`push failed: HTTP 401 Unrecognized client`** — V2 sync now requires the
   same client-gating as V2 login. Less likely (community scripts still work as
   of 2025) but possible.

## Notes on agent deployment

- Store credentials in your agent's secret store, not in `.env` files checked
  into git. The `.env` pattern here is for local smoke-testing only.
- `notify()` is optional. Items land in the user's account regardless; `notify()`
  just makes open clients refresh faster.
- No retry logic. The outer agent loop should handle retry/backoff.

## Files

- `paprika.py` — the module
- `add_items.py` — CLI smoke test
- `.env.example` — credential template
- `requirements.txt` — single dep, `requests`
