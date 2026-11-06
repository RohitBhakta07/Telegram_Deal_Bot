# Progress - Milestone 4 Remediation

Last visited: 2026-11-06T10:17:15Z

## Status
- [x] 1. Investigate reports and current state in `database/db_manager.py`, `database/outbox.py`, and `tests/test_db_manager.py`
- [ ] 2. Fix 1: Double Query Translation in `_PGCursorProxy`
- [ ] 3. Fix 2 & 3: Connection management & leak prevention in `database/outbox.py` and `_PGConnectionProxy` (`close()`, `__enter__`, `__exit__`)
- [ ] 4. Fix 4: `is_link_already_sent()` in PostgreSQL mode and SQLite mode for channel `""`
- [ ] 5. Fix 5: Syntax error on `database/outbox.py:850`
- [ ] 6. Fix 6: Write-through on claim suppression (`resolve_claim(action="suppress")`)
- [ ] 7. Fix 7: Lowercase `TRACKING_QUERY_PARAMS` in `database/outbox.py`
- [ ] 8. Fix 8: Invalidate / Synchronize active channels in FastCache (`add_channel`, `delete_channel`)
- [ ] 9. Fix 9: Dead code cleanup in `get_unresolved_claims()`
- [ ] 10. Fix 10: Add regression tests in `tests/test_db_manager.py` and verify all tests pass
- [ ] 11. Handoff report and message orchestrator
