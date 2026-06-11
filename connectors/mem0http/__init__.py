"""mem0http memory plugin — MemoryProvider over a self-hosted mem0 HTTP service.

This provider replaces the stock Mem0 Platform SaaS connector (api.mem0.ai)
with one that points at a self-hosted mem0 HTTP service, so the agent runtime
and other clients share one memory store.

NOTE: This connector requires the private Hermes agent runtime
(imports from agent.memory_provider, tools.registry, hermes_constants).
It is NOT runnable standalone — it is included here as a reference for the
connector/adapter pattern.

Recall is surface-scoped to "hermes" (own + universal). Capture defaults to
universal surfaces per the memory rubric.

Config via environment variables (or $HERMES_HOME/mem0http.json overrides):
  MEM0HTTP_URL     — base URL of the mem0 service (default http://host.docker.internal:3211)
  MEM0HTTP_SECRET  — Bearer secret (required)
  MEM0HTTP_USER_ID — Memory owner id (default "default")
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any, Dict, List

import httpx

from agent.memory_provider import MemoryProvider
from tools.registry import tool_error

logger = logging.getLogger(__name__)

_SURFACE = "hermes"
_BREAKER_THRESHOLD = 5
_BREAKER_COOLDOWN_SECS = 120


def _load_config() -> dict:
    from hermes_constants import get_hermes_home

    config = {
        "url": os.environ.get("MEM0HTTP_URL", "http://host.docker.internal:3211"),
        "secret": os.environ.get("MEM0HTTP_SECRET", ""),
        "user_id": os.environ.get("MEM0HTTP_USER_ID", "default"),
    }
    config_path = get_hermes_home() / "mem0http.json"
    if config_path.exists():
        try:
            file_cfg = json.loads(config_path.read_text(encoding="utf-8"))
            config.update({k: v for k, v in file_cfg.items() if v not in (None, "")})
        except Exception as e:
            logger.warning("mem0http: ignoring malformed %s, using env defaults: %s", config_path, e)
    return config


PROFILE_SCHEMA = {
    "name": "mem0_profile",
    "description": (
        "Retrieve stored memories relevant to this agent (Hermes-scoped + universal) — "
        "preferences, facts, context. Use at conversation start."
    ),
    "parameters": {"type": "object", "properties": {}, "required": []},
}

SEARCH_SCHEMA = {
    "name": "mem0_search",
    "description": "Search shared memory by meaning. Returns relevant facts ranked by similarity.",
    "parameters": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to search for."},
            "top_k": {"type": "integer", "description": "Max results (default 10, max 50)."},
        },
        "required": ["query"],
    },
}

CONCLUDE_SCHEMA = {
    "name": "mem0_conclude",
    "description": (
        "Store a durable fact about the user (verbatim, no extraction). Use for explicit "
        "preferences, corrections, or decisions. Set always_on / surfaces per the memory rubric."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "conclusion": {"type": "string", "description": "The fact to store."},
            "always_on": {"type": "boolean", "description": "Always-load it? Only if no recall cue exists AND missing it is costly. Default false."},
            "surfaces": {"type": "array", "items": {"type": "string"}, "description": "Surfaces it applies to. Default ['*'] (universal); narrow only if surface-specific."},
        },
        "required": ["conclusion"],
    },
}


class Mem0HttpMemoryProvider(MemoryProvider):
    """Self-hosted shared mem0 engine over HTTP."""

    def __init__(self):
        self._url = ""
        self._secret = ""
        self._user_id = "default"
        self._prefetch_result = ""
        self._prefetch_lock = threading.Lock()
        self._prefetch_thread = None
        self._sync_thread = None
        self._consecutive_failures = 0
        self._breaker_open_until = 0.0

    @property
    def name(self) -> str:
        return "mem0http"

    def is_available(self) -> bool:
        cfg = _load_config()
        return bool(cfg.get("secret") and cfg.get("url"))

    def get_config_schema(self):
        return [
            {"key": "url", "description": "mem0 service base URL", "default": "http://host.docker.internal:3211", "env_var": "MEM0HTTP_URL"},
            {"key": "secret", "description": "mem0 service Bearer secret", "secret": True, "required": True, "env_var": "MEM0HTTP_SECRET"},
            {"key": "user_id", "description": "Memory owner id", "default": "default", "env_var": "MEM0HTTP_USER_ID"},
        ]

    def save_config(self, values, hermes_home):
        from pathlib import Path
        p = Path(hermes_home) / "mem0http.json"
        existing = {}
        if p.exists():
            try:
                existing = json.loads(p.read_text())
            except Exception as e:
                logger.warning("mem0http: ignoring malformed %s on save, overwriting: %s", p, e)
        existing.update(values)
        p.write_text(json.dumps(existing, indent=2))

    def initialize(self, session_id: str, **kwargs) -> None:
        cfg = _load_config()
        self._url = cfg["url"].rstrip("/")
        self._secret = cfg["secret"]
        self._user_id = kwargs.get("user_id") or cfg.get("user_id", "default")

    # -- circuit breaker -----------------------------------------------------
    def _is_breaker_open(self) -> bool:
        if self._consecutive_failures < _BREAKER_THRESHOLD:
            return False
        if time.monotonic() >= self._breaker_open_until:
            self._consecutive_failures = 0
            return False
        return True

    def _record_success(self):
        self._consecutive_failures = 0

    def _record_failure(self):
        self._consecutive_failures += 1
        if self._consecutive_failures >= _BREAKER_THRESHOLD:
            self._breaker_open_until = time.monotonic() + _BREAKER_COOLDOWN_SECS
            logger.warning("mem0http circuit breaker tripped; pausing %ds.", _BREAKER_COOLDOWN_SECS)

    # -- HTTP helpers --------------------------------------------------------
    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._secret}"}

    def _post(self, path: str, payload: dict, timeout: float = 60.0) -> Any:
        r = httpx.post(f"{self._url}{path}", headers=self._headers(), json=payload, timeout=timeout)
        r.raise_for_status()
        return r.json()

    def _get(self, path: str, params: dict, timeout: float = 30.0) -> Any:
        r = httpx.get(f"{self._url}{path}", headers=self._headers(), params=params, timeout=timeout)
        r.raise_for_status()
        return r.json()

    @staticmethod
    def _unwrap(resp: Any) -> list:
        if isinstance(resp, dict):
            return resp.get("results", [])
        if isinstance(resp, list):
            return resp
        return []

    # -- context injection ---------------------------------------------------
    def system_prompt_block(self) -> str:
        return (
            "# Memory (shared mem0 engine)\n"
            "Use mem0_search to recall, mem0_conclude to store durable facts, "
            "mem0_profile for an overview. Memory is shared across agents."
        )

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        if self._prefetch_thread and self._prefetch_thread.is_alive():
            self._prefetch_thread.join(timeout=3.0)
        with self._prefetch_lock:
            result = self._prefetch_result
            self._prefetch_result = ""
        return f"## Recalled memory\n{result}" if result else ""

    def queue_prefetch(self, query: str, *, session_id: str = "") -> None:
        if self._is_breaker_open() or not query:
            return

        def _run():
            try:
                results = self._unwrap(self._post("/search", {
                    "query": query, "surface": _SURFACE, "limit": 5, "user_id": self._user_id,
                }))
                lines = [r.get("memory", "") for r in results if r.get("memory")]
                if lines:
                    with self._prefetch_lock:
                        self._prefetch_result = "\n".join(f"- {line}" for line in lines)
                self._record_success()
            except Exception as e:
                self._record_failure()
                logger.debug("mem0http prefetch failed: %s", e)

        self._prefetch_thread = threading.Thread(target=_run, daemon=True, name="mem0http-prefetch")
        self._prefetch_thread.start()

    def sync_turn(self, user_content: str, assistant_content: str, *, session_id: str = "") -> None:
        if self._is_breaker_open():
            return

        def _sync():
            try:
                # Auto-captured turns: let the engine extract, default universal +
                # on-demand. The always_on judgment is the agent's job via mem0_conclude.
                self._post("/add", {
                    "messages": [
                        {"role": "user", "content": user_content},
                        {"role": "assistant", "content": assistant_content},
                    ],
                    "user_id": self._user_id, "always_on": False, "surfaces": ["*"], "infer": True,
                    "actor": _SURFACE,
                })
                self._record_success()
            except Exception as e:
                self._record_failure()
                logger.warning("mem0http sync failed: %s", e)

        if self._sync_thread and self._sync_thread.is_alive():
            self._sync_thread.join(timeout=5.0)
        self._sync_thread = threading.Thread(target=_sync, daemon=True, name="mem0http-sync")
        self._sync_thread.start()

    # -- tools ---------------------------------------------------------------
    def get_tool_schemas(self) -> List[Dict[str, Any]]:
        return [PROFILE_SCHEMA, SEARCH_SCHEMA, CONCLUDE_SCHEMA]

    def handle_tool_call(self, tool_name: str, args: dict, **kwargs) -> str:
        if self._is_breaker_open():
            return json.dumps({"error": "mem0 engine temporarily unavailable; will retry automatically."})

        if tool_name == "mem0_profile":
            try:
                rows = self._unwrap(self._get("/get_all", {"user_id": self._user_id, "limit": 200}))
                # surface-scope client-side: hermes + universal
                def applies(m):
                    s = (m or {}).get("surfaces") or ([m.get("surface")] if (m or {}).get("surface") else ["*"])
                    return "*" in s or _SURFACE in s
                lines = [r.get("memory", "") for r in rows if r.get("memory") and applies(r.get("metadata"))]
                self._record_success()
                if not lines:
                    return json.dumps({"result": "No memories stored yet."})
                return json.dumps({"result": "\n".join(lines), "count": len(lines)})
            except Exception as e:
                self._record_failure()
                return tool_error(f"Failed to fetch profile: {e}")

        elif tool_name == "mem0_search":
            query = args.get("query", "")
            if not query:
                return tool_error("Missing required parameter: query")
            top_k = min(int(args.get("top_k", 10)), 50)
            try:
                results = self._unwrap(self._post("/search", {
                    "query": query, "surface": _SURFACE, "limit": top_k, "user_id": self._user_id,
                }))
                self._record_success()
                if not results:
                    return json.dumps({"result": "No relevant memories found."})
                items = [{"memory": r.get("memory", ""), "score": r.get("score", 0)} for r in results]
                return json.dumps({"results": items, "count": len(items)})
            except Exception as e:
                self._record_failure()
                return tool_error(f"Search failed: {e}")

        elif tool_name == "mem0_conclude":
            conclusion = args.get("conclusion", "")
            if not conclusion:
                return tool_error("Missing required parameter: conclusion")
            try:
                self._post("/add", {
                    "text": conclusion, "user_id": self._user_id, "infer": False,
                    "always_on": bool(args.get("always_on", False)),
                    "surfaces": args.get("surfaces") or ["*"],
                    "actor": _SURFACE,
                })
                self._record_success()
                return json.dumps({"result": "Fact stored."})
            except Exception as e:
                self._record_failure()
                return tool_error(f"Failed to store: {e}")

        return tool_error(f"Unknown tool: {tool_name}")

    def shutdown(self) -> None:
        for t in (self._prefetch_thread, self._sync_thread):
            if t and t.is_alive():
                t.join(timeout=5.0)


def register(ctx) -> None:
    ctx.register_memory_provider(Mem0HttpMemoryProvider())
