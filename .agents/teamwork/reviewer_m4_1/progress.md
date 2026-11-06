# Progress Heartbeat

**Last visited**: 2026-11-06T10:15:30Z
**Status**: Verification complete. Writing handoff.md and sending verdict.
**Verdict**: REQUEST_CHANGES
**Summary of findings**:
- Critical 1: Double query translation in `_PGCursorProxy.execute()` transforms parameter `%s` into `%%s`, causing psycopg `ProgrammingError: the query has 0 placeholders but 1 parameters were passed`.
- Critical 2: `database/outbox.py` leaks all connections in PostgreSQL mode because `conn.close()` is never called, causing connection pool exhaustion (`PoolTimeout`) after 10 queries.
- Major 3: `is_link_already_sent()` in PostgreSQL mode ignores deals recorded with global channel `""` (legacy `sent_deals` or `save_deal()` without `channel_id`).
- Major 4: `add_channel()` and `delete_channel()` do not invalidate or refresh `_active_channels` in `FastCache`.
- Minor 5: Duplicate dead code return block in `database/outbox.py::get_unresolved_claims()`.
