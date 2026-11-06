# Dead Ends Log

| Iteration | Approach Tried | Why It Failed | Files Touched |
|-----------|---------------|---------------|---------------|
| M2 - Iter 1 | Placing `yield` inside `for attempt in range(retries):` retry loop in `get_db_cursor()` and `get_db_connection()` | When caller raises any exception inside the `with` block, Python's generator `throw()` mechanism catches the exception and attempts to loop to the next retry attempt and `yield` a second time, raising `RuntimeError: generator didn't stop after throw()`. Connection retry must ONLY wrap connection acquisition; once acquired, `yield` must be outside any loop. | `database/engine.py` |
| M2 - Iter 1 | `url = os.environ.get("SUPABASE_DB_URL") or os.environ.get("DATABASE_URL")` without prior stripping | Whitespace string like `"   "` is truthy in Python and shadows valid `DATABASE_URL`. Must strip strings before evaluating truthiness. | `database/engine.py` |
