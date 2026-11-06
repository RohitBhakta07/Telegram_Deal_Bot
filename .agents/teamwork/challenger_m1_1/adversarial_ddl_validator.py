import sys
from pathlib import Path
import re

schema_text = Path("database/pg_schema.sql").read_text(encoding="utf-8")

errors = []
warnings = []

# 1. Statement Separation and Semicolons
# Remove SQL comments
cleaned_lines = []
for line in schema_text.splitlines():
    stripped = line.strip()
    if stripped.startswith("--"):
        continue
    cleaned_lines.append(line)
cleaned_sql = "\n".join(cleaned_lines)

# Split by statements
raw_statements = [s.strip() for s in cleaned_sql.split(";") if s.strip()]
print(f"Total SQL statements: {len(raw_statements)}")

# Check overall parentheses balance
open_parens = cleaned_sql.count("(")
close_parens = cleaned_sql.count(")")
if open_parens != close_parens:
    errors.append(f"Global parentheses mismatch: {open_parens} '(' vs {close_parens} ')'")
else:
    print(f"Parentheses check: Balanced ({open_parens} pairs)")

# Check each statement's parentheses balance
for idx, stmt in enumerate(raw_statements, 1):
    op = stmt.count("(")
    cp = stmt.count(")")
    if op != cp:
        errors.append(f"Statement {idx} has unbalanced parentheses: {op} open vs {cp} close: {stmt[:60]}...")

# 2. Check for trailing commas in CREATE TABLE statements
create_table_regex = re.compile(
    r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-zA-Z0-9_]+)\s*\((.*?)\)$",
    re.DOTALL | re.IGNORECASE
)

tables_defined = {}
table_order = []

for idx, stmt in enumerate(raw_statements, 1):
    if stmt.upper().startswith("CREATE TABLE"):
        m = create_table_regex.match(stmt)
        if not m:
            errors.append(f"Statement {idx} could not be parsed as CREATE TABLE: {stmt[:80]}")
            continue
        tbl_name = m.group(1).lower()
        body = m.group(2).strip()
        
        # Check trailing comma before closing paren
        # Strip trailing whitespace and check last non-whitespace char of body
        if body.rstrip().endswith(","):
            errors.append(f"Table '{tbl_name}' has an illegal trailing comma before closing parenthesis!")
        
        # Check table name length (Postgres identifier limit is 63 chars)
        if len(tbl_name) > 63:
            errors.append(f"Table name '{tbl_name}' exceeds PostgreSQL 63 character limit ({len(tbl_name)})")
            
        tables_defined[tbl_name] = body
        table_order.append(tbl_name)

print(f"Successfully identified {len(tables_defined)} tables in dependency order: {table_order}")

# 3. Parse columns, data types, constraints, and check FK ordering & types
column_catalog = {} # table -> {col_name: col_type}
pk_catalog = {} # table -> list of pk cols
fk_catalog = [] # list of (table, col, ref_table, ref_col)

VALID_TYPES = {"BIGINT", "INTEGER", "TEXT", "DOUBLE PRECISION", "TIMESTAMPTZ"}

for tbl_name, body in tables_defined.items():
    column_catalog[tbl_name] = {}
    pk_catalog[tbl_name] = []
    
    # Split items by top-level commas (ignoring commas inside parentheses)
    items = []
    current_item = []
    depth = 0
    for char in body:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            items.append("".join(current_item).strip())
            current_item = []
            continue
        current_item.append(char)
    if current_item:
        items.append("".join(current_item).strip())
        
    for item in items:
        # Check if table-level constraint
        if re.match(r"^PRIMARY\s+KEY\s*\((.*?)\)", item, re.IGNORECASE):
            pk_match = re.match(r"^PRIMARY\s+KEY\s*\((.*?)\)", item, re.IGNORECASE)
            pks = [c.strip().lower() for c in pk_match.group(1).split(",")]
            pk_catalog[tbl_name].extend(pks)
        elif re.match(r"^FOREIGN\s+KEY\s*\((.*?)\)\s+REFERENCES\s+([a-zA-Z0-9_]+)\s*\((.*?)\)", item, re.IGNORECASE):
            fk_match = re.match(r"^FOREIGN\s+KEY\s*\((.*?)\)\s+REFERENCES\s+([a-zA-Z0-9_]+)\s*\((.*?)\)", item, re.IGNORECASE)
            src_col = fk_match.group(1).strip().lower()
            ref_tbl = fk_match.group(2).strip().lower()
            ref_col = fk_match.group(3).strip().lower()
            fk_catalog.append((tbl_name, src_col, ref_tbl, ref_col))
        elif re.match(r"^UNIQUE\s*\((.*?)\)", item, re.IGNORECASE):
            pass
        else:
            # Column definition: name type [constraints]
            tokens = item.split()
            col_name = tokens[0].lower()
            if len(col_name) > 63:
                errors.append(f"Column name '{col_name}' in table '{tbl_name}' exceeds 63 characters")
                
            # Determine type
            remaining = item[len(tokens[0]):].strip()
            matched_type = None
            for vt in sorted(VALID_TYPES, key=lambda x: -len(x)):
                if remaining.upper().startswith(vt):
                    matched_type = vt
                    break
            if not matched_type:
                errors.append(f"Unrecognized or invalid PostgreSQL type in '{tbl_name}.{col_name}': {remaining[:30]}")
            else:
                column_catalog[tbl_name][col_name] = matched_type
                
            # Check inline primary key
            if "PRIMARY KEY" in item.upper():
                pk_catalog[tbl_name].append(col_name)
                
            # Check inline REFERENCES
            ref_match = re.search(r"REFERENCES\s+([a-zA-Z0-9_]+)\s*\(\s*([a-zA-Z0-9_]+)\s*\)", item, re.IGNORECASE)
            if ref_match:
                ref_tbl = ref_match.group(1).strip().lower()
                ref_col = ref_match.group(2).strip().lower()
                fk_catalog.append((tbl_name, col_name, ref_tbl, ref_col))
                
            # Check identity syntax
            if "GENERATED" in item.upper():
                if not re.search(r"GENERATED\s+ALWAYS\s+AS\s+IDENTITY", item, re.IGNORECASE):
                    errors.append(f"Invalid GENERATED syntax in '{tbl_name}.{col_name}': expected 'GENERATED ALWAYS AS IDENTITY'")
                if matched_type != "BIGINT":
                    errors.append(f"Identity column '{tbl_name}.{col_name}' is '{matched_type}', expected 'BIGINT'")

# 4. Validate Primary Keys
for tbl, pks in pk_catalog.items():
    if not pks:
        errors.append(f"Table '{tbl}' has NO primary key defined!")
    for pk in pks:
        if pk not in column_catalog[tbl]:
            errors.append(f"Primary key '{pk}' not found in columns of table '{tbl}'")

# 5. Validate Foreign Keys & Table Ordering
for src_tbl, src_col, ref_tbl, ref_col in fk_catalog:
    # Target table must exist
    if ref_tbl not in tables_defined:
        errors.append(f"Foreign key in '{src_tbl}.{src_col}' references non-existent table '{ref_tbl}'")
        continue
    # Target table must be created before (or same table for self-reference)
    src_idx = table_order.index(src_tbl)
    ref_idx = table_order.index(ref_tbl)
    if ref_idx > src_idx:
        errors.append(f"Foreign key ordering violation: '{src_tbl}' (pos {src_idx}) references '{ref_tbl}' (pos {ref_idx}) before it is created!")
    # Target column must exist
    if ref_col not in column_catalog[ref_tbl]:
        errors.append(f"Foreign key in '{src_tbl}.{src_col}' references non-existent column '{ref_tbl}.{ref_col}'")
        continue
    # Column types must match!
    src_type = column_catalog[src_tbl].get(src_col)
    ref_type = column_catalog[ref_tbl].get(ref_col)
    if src_type != ref_type:
        errors.append(f"Foreign key type mismatch: '{src_tbl}.{src_col}' ({src_type}) -> '{ref_tbl}.{ref_col}' ({ref_type})")

# 6. Validate Index Statements
index_regex = re.compile(
    r"CREATE\s+INDEX\s+IF\s+NOT\s+EXISTS\s+([a-zA-Z0-9_]+)\s+ON\s+([a-zA-Z0-9_]+)\s*\((.*?)\)$",
    re.IGNORECASE
)
index_count = 0
for idx, stmt in enumerate(raw_statements, 1):
    if stmt.upper().startswith("CREATE INDEX"):
        index_count += 1
        m = index_regex.match(stmt)
        if not m:
            errors.append(f"Index statement {idx} failed to parse: {stmt}")
            continue
        idx_name = m.group(1).lower()
        target_tbl = m.group(2).lower()
        col_list = m.group(3).strip()
        
        if len(idx_name) > 63:
            errors.append(f"Index name '{idx_name}' exceeds 63 characters limit")
            
        if target_tbl not in tables_defined:
            errors.append(f"Index '{idx_name}' targets non-existent table '{target_tbl}'")
            continue
            
        cols = [c.strip().split()[0].lower() for c in col_list.split(",")]
        for c in cols:
            if c not in column_catalog[target_tbl]:
                errors.append(f"Index '{idx_name}' references non-existent column '{target_tbl}.{c}'")

print(f"Validated {index_count} CREATE INDEX statements.")

# 7. Validate INSERT INTO statements
insert_count = 0
for idx, stmt in enumerate(raw_statements, 1):
    if stmt.upper().startswith("INSERT INTO"):
        insert_count += 1
        ins_match = re.match(
            r"INSERT\s+INTO\s+([a-zA-Z0-9_]+)\s*\((.*?)\)\s*VALUES\s*\((.*?)\)\s*ON\s+CONFLICT\s*\((.*?)\)\s*DO\s+NOTHING",
            stmt,
            re.IGNORECASE | re.DOTALL
        )
        if not ins_match:
            errors.append(f"INSERT statement {idx} failed to match ON CONFLICT DO NOTHING structure: {stmt}")
            continue
        ins_tbl = ins_match.group(1).lower()
        cols = [c.strip().lower() for c in ins_match.group(2).split(",")]
        conflict_col = ins_match.group(4).strip().lower()
        
        if ins_tbl not in tables_defined:
            errors.append(f"INSERT targets non-existent table '{ins_tbl}'")
        for c in cols:
            if c not in column_catalog.get(ins_tbl, {}):
                errors.append(f"INSERT column '{c}' not found in table '{ins_tbl}'")
        if conflict_col not in pk_catalog.get(ins_tbl, []):
            errors.append(f"ON CONFLICT target '{conflict_col}' is not a PRIMARY KEY of '{ins_tbl}'")

print(f"Validated {insert_count} INSERT statements.")

# Summary Report
print("\n=== ADVERSARIAL VALIDATION REPORT ===")
if errors:
    print(f"FAILED with {len(errors)} error(s):")
    for err in errors:
        print(f" - [ERROR] {err}")
    sys.exit(1)
else:
    print("PASSED: Zero syntax errors, zero missing columns, zero ordering violations, zero type mismatches!")
