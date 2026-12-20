# NEXUS v2.3.0 — Final Stable Release

NEXUS v2.3.0 brings the core orchestration, workspace and API gateway capabilities together in a locally hosted AI infrastructure platform.

- Authenticated native API with scoped, revocable API keys, expiration, rotation and usage limits.
- Documented compatibility with OpenAI clients for Models, Chat Completions and Responses, including SSE streaming.
- Sequential, parallel and hybrid multi-agent execution, with checkpoints and recovery.
- Hybrid Decision Engine with local decisions and optional specialized models.
- Token budgets and accounting, internal quotas and observed provider limits, with financial policy enforcement.
- Persistent project workspaces, verified real-file artifacts, version history and ZIP exports with manifests.
- Python and JavaScript SDKs and cURL examples.
- SQLite schema 7, encrypted credential vault and project isolation.

The local regression suite passed 82 Python tests. The JavaScript SDK and JSDOM interface checks, including selected axe-core accessibility rules, passed. Full Chromium execution was blocked by the local sandbox, and live provider inference was not performed. See the [validation report](RELEASE-VALIDATION.md) for details.

For installation and configuration, see the [README](../README.md). See the [changelog](../CHANGELOG.md) for the full change history and [roadmap](ROADMAP.md) for known limitations.
