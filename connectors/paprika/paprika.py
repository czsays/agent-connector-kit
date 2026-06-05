"""Paprika v3 cloud sync — minimal write-only client for grocery items.

Auth: POST /api/v1/account/login/ (email+password). V2 login added client-gating
in Sep 2024; V1 still accepts plain credentials and the returned JWT works against
V2 sync endpoints.

Sync: POST /api/v2/sync/groceries/ — multipart form with single `data` field,
value = gzip-compressed JSON array of item objects.

Optional: POST /api/v2/sync/notify/ to nudge other clients to pull.

Field shapes derived from local Mac Core Data DB (~/Library/Group Containers/
72KVKW69K8.com.hindsightlabs.paprika.mac.v3) cross-referenced with
github.com/johnwbyrd/kappari conventions (snake_case, uppercase UUIDs,
SHA256-of-random-GUID sync_hash). Some wire-field names are best-guess; the
first live test will confirm.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import uuid
from typing import Iterable, Optional

import requests

BASE = "https://www.paprikaapp.com"

# Default grocery list UID — account-specific. This is intentionally empty; you
# must supply your own. To discover your list UIDs, sync the Paprika app on Mac
# and inspect the local Core Data DB at:
#   ~/Library/Group Containers/72KVKW69K8.com.hindsightlabs.paprika.mac.v3/
# or intercept a sync GET via mitmproxy to see the list objects returned by the API.
# Pass list_uid= explicitly in all callers rather than relying on this default.
DEFAULT_LIST_UID = ""

USER_AGENT = "paprika-bridge/0.1"


class PaprikaError(RuntimeError):
    pass


def gen_uid() -> str:
    return str(uuid.uuid4()).upper()


def gen_sync_hash() -> str:
    # SHA256 of a fresh random UUID (uppercase hex). Paprika's change-detection
    # token; regenerated on every write.
    return hashlib.sha256(gen_uid().encode("utf-8")).hexdigest().upper()


def login(email: str, password: str, *, session: Optional[requests.Session] = None) -> str:
    """Authenticate via V1 login and return a JWT token."""
    sess = session or requests.Session()
    r = sess.post(
        f"{BASE}/api/v1/account/login/",
        data={"email": email, "password": password},
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=15,
    )
    if not r.ok:
        raise PaprikaError(f"login failed: HTTP {r.status_code}: {r.text[:200]}")
    payload = r.json()
    token = (payload.get("result") or {}).get("token")
    if not token:
        raise PaprikaError(f"login response missing token: {payload}")
    return token


def build_item(
    name: str,
    *,
    list_uid: str = DEFAULT_LIST_UID,
    ingredient: Optional[str] = None,
    quantity: str = "",
    instruction: str = "",
    recipe: str = "",
    aisle: str = "",
    aisle_uid: str = "",
    order_flag: int = 0,
    purchased: bool = False,
) -> dict:
    """Build a single grocery item payload.

    Pass only `name` for the SMS-to-grocery flow; Paprika's clients will parse
    the line and auto-assign an aisle via the local ingredient dictionary on
    next sync.
    """
    return {
        "uid": gen_uid(),
        "name": name,
        "ingredient": ingredient if ingredient is not None else name,
        "quantity": quantity,
        "instruction": instruction,
        "recipe": recipe,
        "aisle": aisle,
        "aisle_uid": aisle_uid,
        "list_uid": list_uid,
        "order_flag": order_flag,
        "purchased": purchased,
        "separate": False,
        "deleted": False,
        "sync_hash": gen_sync_hash(),
    }


def push_items(
    token: str,
    items: list[dict],
    *,
    session: Optional[requests.Session] = None,
) -> dict:
    """POST grocery items as a gzip-compressed JSON array in multipart `data`."""
    if not items:
        return {"result": True, "note": "no items"}
    sess = session or requests.Session()
    body = gzip.compress(json.dumps(items).encode("utf-8"))
    r = sess.post(
        f"{BASE}/api/v2/sync/groceries/",
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
        files={"data": ("file", body, "application/octet-stream")},
        timeout=30,
    )
    if not r.ok:
        raise PaprikaError(f"push failed: HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


def notify(token: str, *, session: Optional[requests.Session] = None) -> dict:
    """Nudge other clients to pull. Non-essential — items are durable without it."""
    sess = session or requests.Session()
    r = sess.post(
        f"{BASE}/api/v2/sync/notify/",
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
        timeout=15,
    )
    if not r.ok:
        raise PaprikaError(f"notify failed: HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


def add(
    token: str,
    names: Iterable[str],
    *,
    list_uid: str = DEFAULT_LIST_UID,
) -> dict:
    """Build items from a list of name strings and push in one request."""
    items = [build_item(n.strip(), list_uid=list_uid) for n in names if n and n.strip()]
    return push_items(token, items)
