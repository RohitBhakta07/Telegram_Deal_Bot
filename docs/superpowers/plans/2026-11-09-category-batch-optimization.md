# Comprehensive Category Editor Optimization & Discount Inheritance Plan

## 1. Executive Summary
This plan covers two tightly integrated enhancements:
1. **Nearest-Ancestor Discount Inheritance (`reversed(path)`)**:
   - Align minimum discount inheritance with `quality_priority_weight` and `post_format`.
   - When a child category explicitly specifies a discount (e.g. `Oversized = 75%`), that explicit discount overrides its broader parent (e.g. `Shirts = 72%`) for itself and all its descendants.
   - If a category is set to `Default`, it inherits the discount from its nearest explicit ancestor.
2. **Category Batch Optimization & Fluid Typing**:
   - Implement `add_categories_batch()` in `database/category_repository.py`.
   - Reduce network queries from 29 down to 4-5 when adding multiple child keywords.
   - Refactor `/category/editor/children` in `dashboard/category_editor.py`.
   - Update `dashboard/static/js/category-editor.js` to ensure typing comma or Enter adds blocks smoothly without freezing input.

---

## 2. Security & Architectural Audit

| Area | Protection / Guard |
| :--- | :--- |
| **SQL Injection** | Parameterized queries (`%s` on PostgreSQL, `?` on SQLite) via `_t()`. Zero string formatting. |
| **Authentication & CSRF** | Strict `@login_required` and `@csrf_required` maintained. |
| **DoS / Input Validation** | Max 100 keywords per batch, max 120 chars per name, trimmed and deduplicated case-insensitively. |
| **XSS** | Category names Unicode normalized (`NFKC`), rendered in DOM via `textContent`. |
| **Concurrency & Revisions** | `_check_revision_or_raise` enforced at transaction start. Atomic SQL transaction (`BEGIN IMMEDIATE ... COMMIT`). |
| **Cycle Prevention** | `_check_parent_and_cycles` validated once for the batch parent. |
| **Cache Invalidation** | `FastCache.invalidate_categories()` called immediately upon transaction commit. |

---

## 3. Tasks & Implementation Steps

- [x] **Task 1: Nearest Ancestor Discount Inheritance**
  - In `analyzer/category_tree.py`: Update `min_discount` resolution from `for n in path:` to `for n in reversed(path):`.
  - In `dashboard/templates/categories.html`: Update banner text to "Nearest explicit parent discount applies."
  - Update `tests/test_category_editor_fixes.py` to test nearest-ancestor child override behavior.

- [x] **Task 2: Implement `add_categories_batch` in `database/category_repository.py`**
  - Implement batch validation (parent exists, no cycles, inherit quality weight once).
  - Bulk filter against existing sibling names in one query.
  - Insert categories with parameter binding and `RETURNING id`.
  - Increment tree revision **once** via `increment_tree_revision(c)`.
  - Invalidate category cache via `FastCache.invalidate_categories()`.

- [x] **Task 3: Refactor `/category/editor/children` in `dashboard/category_editor.py`**
  - Route keyword creation through `repo.add_categories_batch()`.
  - Maintain exact JSON response schema `{"added_ids": [...]}`.

- [x] **Task 4: Polish Frontend Typing Experience in `dashboard/static/js/category-editor.js`**
  - In `addInput()`, allow fluid entry of keywords.
  - Clear the input box immediately on submit so user can continue without delay.
  - Prevent duplicate in-flight submissions with clear visual feedback.

- [x] **Task 5: Automated Testing & Verification**
  - Add comprehensive test suite in `tests/test_category_batch_optimization.py` (5/5 passed).
  - Verify all 567 tests pass with 100% success (`pytest -q` passed in 84.72s).
