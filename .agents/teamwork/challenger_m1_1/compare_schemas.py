import sys
from pathlib import Path

sys.path.insert(0, str(Path(".").resolve()))

import sqlite3
import tempfile
import re
from database.migrations import run_migrations

with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as f:
    temp_db = Path(f.name)

conn = None
try:
    v = run_migrations(temp_db)
    print(f'Migrated SQLite DB to version: {v}')
    
    conn = sqlite3.connect(temp_db)
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    sqlite_tables = {row[0] for row in cur.fetchall()}
    print(f'Total SQLite tables: {len(sqlite_tables)}')
    
    pg_sql = Path('database/pg_schema.sql').read_text(encoding='utf-8')
    pg_matches = re.findall(r'CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-zA-Z0-9_]+)\s*\((.*?)\);', pg_sql, re.DOTALL | re.IGNORECASE)
    pg_tables = {m[0].lower(): m[1] for m in pg_matches}
    print(f'Total PG tables: {len(pg_tables)}')
    
    missing_in_pg = sqlite_tables - set(pg_tables.keys())
    extra_in_pg = set(pg_tables.keys()) - sqlite_tables
    print(f'Missing in PG: {missing_in_pg}')
    print(f'Extra in PG: {extra_in_pg}')
    
    has_column_mismatch = False
    for tbl in sorted(sqlite_tables):
        cur.execute(f'PRAGMA table_info({tbl})')
        sqlite_cols = {row[1]: (row[2], row[3], row[4], row[5]) for row in cur.fetchall()}
        
        pg_body = pg_tables.get(tbl, '')
        for col_name, (col_type, notnull, dflt, pk) in sqlite_cols.items():
            match = re.search(rf'\b{col_name}\b([^\n,]*)', pg_body, re.IGNORECASE)
            if not match:
                print(f'[MISSING COL] Table {tbl} missing column {col_name}')
                has_column_mismatch = True
    
    if not has_column_mismatch:
        print('SUCCESS: All SQLite tables and columns are present in PostgreSQL schema!')
finally:
    if conn:
        conn.close()
    if temp_db.exists():
        try:
            temp_db.unlink()
        except Exception:
            pass
