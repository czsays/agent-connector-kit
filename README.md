# archer

[![ci](https://github.com/czsays/agent-connector-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/czsays/agent-connector-kit/actions/workflows/ci.yml)

Reference example: how to structure agent connectors that plug into an agent runtime.

This repo contains two connectors. They deliberately differ in how standalone they
are — one runs with nothing but your own credentials, the other is wired into a
private runtime and is included to show the adapter pattern, not as runnable code.

**This is not a fully-runnable package.** See the per-connector status below.

---

## Connectors

### `connectors/paprika/`

Minimal write-only Python client for Paprika Recipe Manager 3's cloud sync API.
Adds grocery items by POSTing to the cloud sync endpoint — reverse-engineered
wire format, single dep (`requests`).

**Status: self-contained, but untested against the live API.** You can run it
with your own Paprika credentials. The wire schema is best-guess from local DB
inspection; the first live POST may need schema corrections. See the connector's
own [README](connectors/paprika/README.md) for details and failure-mode guidance.

### `connectors/mem0http/`

A `MemoryProvider` adapter that points an agent runtime at a self-hosted
mem0 HTTP service instead of the Mem0 Platform SaaS (api.mem0.ai). Implements
prefetch-on-session-start, turn-level sync, circuit-breaker logic, and three
tool schemas (`mem0_profile`, `mem0_search`, `mem0_conclude`).

**Status: NOT standalone.** This connector imports from the private Hermes agent
runtime (`agent.memory_provider`, `tools.registry`, `hermes_constants`). It will
not run outside of that runtime. It is included here to show:
- the `MemoryProvider` adapter interface
- how to wire an HTTP-backed memory service into an agent's tool-call loop
- circuit-breaker and async prefetch patterns for unreliable external services

To run it you would need a compatible `MemoryProvider` base class, a running
[mem0 HTTP service](https://github.com/mem0ai/mem0), and the corresponding
`register()` hook in your agent runtime. See `.env.example` for configuration.

---

## Structure

```
connectors/
  paprika/
    paprika.py          # cloud sync client
    add_items.py        # CLI smoke test
    .env.example        # PAPRIKA_EMAIL / PAPRIKA_PASSWORD
    requirements.txt    # requests>=2.31
  mem0http/
    __init__.py         # MemoryProvider adapter (requires Hermes runtime)
    .env.example        # MEM0HTTP_URL / MEM0HTTP_SECRET / MEM0HTTP_USER_ID
requirements.txt        # top-level dep summary (per-connector notes)
LICENSE
```

---

## License

MIT — see [LICENSE](LICENSE).
