# Category Comma Batch Entry Design

**Date**: 2026-11-10  
**Status**: Approved  
**Author**: Assistant & User  

---

## 1. Intent & Context
Previously in the Category Editor (`/categories`), typing a comma (`,`) immediately triggered a form submission adding only the single token before the comma. This caused:
- Accidental premature additions when typing phrases or lists.
- Slowness because every comma triggered a network mutation and tree refresh.
- Inability to type or paste a comma-separated list of keywords (e.g. `t-shirts, pents, shirts`).

The user requested that typing a comma must NOT submit immediately. Instead, the user can freely type a comma-separated list in the input field, and pressing **Enter** (or clicking **+ Add**) parses the comma-separated items and adds all of them as distinct category nodes in a single batch.

---

## 2. Requirements & Goals

### Goals:
1. Typing a comma (`,`) in any category input (`ce-root-input` or child input) does NOT submit the form. Comma is treated as regular text.
2. Pressing **Enter** or clicking **+ Add** (or **+ Add category**) submits the input text.
3. The input text is split by comma (and/or newline), extra whitespace trimmed, empty entries ignored, and all valid items added to the category level.
4. Update UI labels and helper texts so users know they can write comma-separated items and press Enter.

### Non-Goals:
- Modifying backend category tree resolution or discount inheritance rules.
- Introducing complex client-side chip tokens inside the raw text box before submission.

---

## 3. Architecture & Approach

### Approach: Native Comma List & Enter Submission (Approved)
1. **Frontend (`dashboard/static/js/category-editor.js`)**:
   - In `addInput(parent, container)`:
     - Remove `|| event.key === ','` from the `keydown` event listener.
     - Keep `event.key === 'Enter'` (with `!event.isComposing`).
     - Update hint text from `"Comma or Enter adds blocks..."` to `"Type keywords separated by comma (e.g. t-shirts, pents, shirts) and press Enter to add."`
   - In `ce-root-input`:
     - Remove `event.key === ','` from `ce-root-input` `keydown` event listener.
2. **Backend (`dashboard/category_editor.py` & `database/category_repository.py`)**:
   - `repo.split_keywords(text)` already splits by `[,\r\n]+`, trims each item, normalizes, deduplicates, and passes the list to `repo.add_categories_batch()`.
   - Ensure edge cases (like trailing commas, multiple consecutive commas, empty spaces) are cleanly handled.
3. **Tests (`tests/test_category_batch_optimization.py`)**:
   - Add unit/integration tests confirming comma-separated strings (e.g., `"t-shirts, pents, shirts"`) via `/category/editor/children` create exactly 3 separate nodes.

