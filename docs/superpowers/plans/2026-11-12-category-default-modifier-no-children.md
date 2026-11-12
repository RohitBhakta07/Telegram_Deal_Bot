# Category Default Modifier & Unchecked Children Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Change the default category/keyword configuration across all creation pathways so new categories and keywords default to `search_role = 'modifier'` and `children_enabled = False` (Explore children unchecked).

**Architecture:** Update default parameters in `category_repository.add_category`, `category_repository.add_categories_batch`, `dashboard/category_editor.py` (`/category/editor/children` and `/category/editor/save`), and `dashboard/app.py` (`/category/add`). Maintain backwards compatibility for callers that explicitly specify `search_role` or `children_enabled`.

**Tech Stack:** Python 3.15, Flask, SQLite/PostgreSQL, pytest.

**Spec:** User request to set default `search_role = 'modifier'` and `children_enabled = False` anywhere categories/keywords are added.

---

### Task 1: Write Unit & Integration Tests for New Defaults

**Files:**
- Create: `tests/test_category_default_modifier.py`

- [ ] **Step 1: Write failing tests for category creation defaults**
  - Verify `repo.add_category("TestCat")` defaults to `cat.search_role == "modifier"` and `cat.children_enabled is False`.
  - Verify `repo.add_categories_batch(["Item1", "Item2"], parent_id=None)` defaults to `search_role == "modifier"` and `children_enabled is False`.
  - Verify `/category/editor/children` endpoint creates nodes with `search_role == "modifier"` and `children_enabled is False`.
  - Verify `/category/editor/save` without explicit `search_role`/`children_enabled` defaults to `"modifier"` and `False`.
  - Verify explicit overrides (e.g. `search_role="group"`, `children_enabled=True`) are preserved.

- [ ] **Step 2: Run test suite to verify tests fail**
  - Run `pytest tests/test_category_default_modifier.py` and confirm failure.

---

### Task 2: Implement Defaults in Repository & Dashboard Endpoints

**Files:**
- Modify: `database/category_repository.py`
- Modify: `dashboard/category_editor.py`
- Modify: `dashboard/app.py`

- [ ] **Step 1: Update `database/category_repository.py`**
  - Change default of `search_role` in `add_category` to `"modifier"`.
  - Change default of `children_enabled` in `add_category` to `False`.
  - Change default of `search_role` in `add_categories_batch` to `"modifier"`.
  - Change default of `children_enabled` in `add_categories_batch` to `False`.

- [ ] **Step 2: Update `dashboard/category_editor.py`**
  - In `category_editor_children`: set `search_role = 'modifier'` and pass `children_enabled=False` to `add_categories_batch`.
  - In `category_editor_save`: set defaults for new categories (`search_role` -> `'modifier'`, `children_enabled` -> `False`).

- [ ] **Step 3: Update `dashboard/app.py`**
  - In `category_add`: default `search_role` to `'modifier'` and `children_enabled` to `False` when omitted.

- [ ] **Step 4: Run tests to verify they pass**
  - Run `pytest tests/test_category_default_modifier.py` and confirm all tests pass.

---

### Task 3: Regression Testing & Verification

**Files:**
- Test: All category test suites (`tests/test_category*.py`)

- [ ] **Step 1: Run full category test suite**
  - Run `pytest (Get-ChildItem tests/test_category*.py)` and ensure all tests pass without regressions.
- [ ] **Step 2: Verify git diff is clean and targeted**
