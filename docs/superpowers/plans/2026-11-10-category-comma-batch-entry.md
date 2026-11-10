# Category Comma Batch Entry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Allow users to type comma-separated keywords (e.g. `t-shirts, pents, shirts`) without premature comma submission, adding all keywords at once only when Enter is pressed or "+ Add" is clicked.

**Architecture:** Remove comma interception in `dashboard/static/js/category-editor.js`, update helper labels, and leverage existing backend `split_keywords()` + `add_categories_batch()` to process comma-separated queries in a single atomic batch transaction.

**Tech Stack:** JavaScript (ES6), Flask, Python, SQLite/PostgreSQL, Pytest.

**Spec:** `docs/superpowers/specs/2026-11-10-category-comma-batch-entry-design.md`

## Global Constraints
- Preserve dual-engine compatibility (PostgreSQL / Supabase + SQLite fallback).
- All existing 569 tests must pass with 100% success.
- Do not introduce external JS dependencies.

## Review Focus
- Comma typing in inputs must never trigger submission or page freeze.
- Trailing or multiple consecutive commas (e.g. `t-shirts, , pents,`) must not create empty keyword nodes.
- Preserves multi-word phrases with spaces (e.g. `running shoes, slim fit jeans`).
- Root main category input (`ce-root-input`) and child keyword inputs behave identically.
- Retains tree revision consistency across batch insertion.

---

### Task 1: Backend Comma Batch Verification & Tests

**Files:**
- Test: `tests/test_category_batch_optimization.py`

**Interfaces:**
- Consumes: `POST /category/editor/children` with payload `{"parent_id": int | null, "text": str, "revision": int}`
- Produces: JSON response `{"added_ids": list[int], "nodes": list[dict], "revision": int}`

- [ ] **Step 1: Write the failing/verifying test**
Add a test in `tests/test_category_batch_optimization.py` asserting that passing `"t-shirts, pents, shirts"` to `/category/editor/children` creates 3 nodes, trims whitespace, and ignores empty tokens from extra commas.

- [ ] **Step 2: Run test to verify behavior**
Run: `.\.venv\Scripts\python.exe -m pytest tests/test_category_batch_optimization.py -k "test_endpoint_category_editor_children_comma_separated" -v`

- [ ] **Step 3: Verify pass**
Verify that the test passes or identify any edge case in `split_keywords`.

---

### Task 2: Frontend Keydown Listener Update & Copy Refresh

**Files:**
- Modify: `dashboard/static/js/category-editor.js:150-165`
- Modify: `dashboard/static/js/category-editor.js:250-255`
- Modify: `dashboard/templates/categories.html:27-30`

**Interfaces:**
- Consumes: Native keyboard events in the browser.
- Produces: Form submission only on `Enter` keypress or click of `+ Add` / `+ Add category` button.

- [ ] **Step 1: Update `dashboard/static/js/category-editor.js`**
  - In `addInput(parent, container)`: change `event.key === 'Enter' || event.key === ','` to `event.key === 'Enter'`.
  - In `addInput(parent, container)`: update helper text element to `'Type keywords separated by comma (e.g. t-shirts, pents, shirts) and press Enter to add.'`.
  - In `ce-root-input`: remove the comma event listener `event.key === ','`.
- [ ] **Step 2: Update `dashboard/templates/categories.html`**
  - Update root input placeholder to `'New main categories (comma-separated)...'`.
- [ ] **Step 3: Verification**
  - Run full test suite: `.\.venv\Scripts\python.exe -m pytest -q`.
- [ ] **Step 4: Commit and Push**
  - Commit changes with message `feat(dashboard): support comma-separated keywords on Enter in category editor`.
  - Push to `main`.

