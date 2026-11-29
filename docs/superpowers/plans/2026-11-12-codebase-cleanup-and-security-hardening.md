# Codebase Cleanup, Security Hardening & File Organization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Clean up obsolete scratch files, untrack 84 historical agent session logs, relocate loose scripts and documentation, harden `.gitignore` for GitHub leak prevention, establish Antigravity agent safety guidelines, and verify all 578 tests remain 100% passing.

**Architecture:** Approach 1 (Surgical Clean & Consolidate) executed in bite-sized, verified steps:
1. Purge dead files & untrack `.agents/teamwork/` from git.
2. Update `.gitignore` to prevent any sensitive credentials, session logs, or agent scratch files from reaching GitHub.
3. Move standalone CLI utilities into `scripts/` and root documentation into `docs/`.
4. Create `docs/ANTIGRAVITY_AGENT_GUIDELINES.md` for AI agent safety & state persistence.
5. Verify test suite (578 tests) passes with zero regressions.

**Tech Stack:** Python 3.15, Git, Pytest.

**Spec:** [`docs/superpowers/specs/2026-11-12-codebase-cleanup-and-security-hardening-design.md`](file:///d:/Development/08_GitHub_Repos/Telegram_Deal_Bot/docs/superpowers/specs/2026-11-12-codebase-cleanup-and-security-hardening-design.md)

---

## Global Constraints
- All 578 unit and integration tests must pass without regressions (`.venv\Scripts\pytest.exe`).
- Do NOT move `main.py`, `runtime_*.py`, `secret_store.py`, `config.py`, or any core runtime modules imported across the project.
- No sensitive keys, database URLs, session strings, or `.env` files may ever be staged or pushed to git.

---

## Review Focus
- Untracking `.agents/teamwork/` must not delete local user working files if needed; use `git rm -r --cached .agents`.
- Moving `login_userbot.py` and `reset_dashboard_login.py` to `scripts/` must verify their internal imports still resolve.
- Relocating documentation files (`START_HERE_AI_AGENT.md`, etc.) must not break references in `README.md`.
- Staged git changes must strictly contain no sensitive data.

---

### Task 1: Untrack Agent Churn & Delete Dead Code
**Files:**
- Delete: `scratch_test_scrape.py`
- Untrack: `.agents/teamwork/` (84 tracked files)
- Purge: `temp_media_frames/`, `temp_screenshots/`, `tmp/category-editor-verification/`

- [ ] **Step 1: Delete `scratch_test_scrape.py`**
  Remove unreferenced scratch file via `git rm scratch_test_scrape.py`.
- [ ] **Step 2: Untrack `.agents` from git index**
  Run `git rm -r --cached .agents` to remove all 84 session markdown dumps from git tracking without deleting local records.
- [ ] **Step 3: Clean temporary runtime frames & screenshots**
  Clear leftover screenshots in `tmp/category-editor-verification` and empty `temp_media_frames/`, `temp_screenshots/`.
- [ ] **Step 4: Verify git status reflects untracked status**
  Run `git status` to verify `scratch_test_scrape.py` is removed and `.agents/` is untracked.

---

### Task 2: Harden `.gitignore` Against GitHub Leaks
**Files:**
- Modify: `.gitignore`

- [ ] **Step 1: Update `.gitignore` with `.agents/` and temporary directories**
  Ensure `.agents/`, `.agents/**`, `temp_media_frames/`, `temp_screenshots/`, `tmp/`, `*.log`, `auth_audit.log`, and `*.session` are strictly ignored.
- [ ] **Step 2: Verify git ignores them properly**
  Run `git check-ignore -v .agents/teamwork/worker_m1/BRIEFING.md` and `git check-ignore -v auth_audit.log`.

---

### Task 3: Consolidate Standalone Maintenance Scripts & Documentation
**Files:**
- Move: `login_userbot.py` -> `scripts/login_userbot.py`
- Move: `reset_dashboard_login.py` -> `scripts/reset_dashboard_login.py`
- Move: `START_HERE_AI_AGENT.md` -> `docs/START_HERE_AI_AGENT.md`
- Move: `TEST_INFRA.md` -> `docs/TEST_INFRA.md`
- Move: `TEST_READY.md` -> `docs/TEST_READY.md`
- Move: `IMPLEMENTATION_CHANGES.md` -> `docs/IMPLEMENTATION_CHANGES.md`

- [ ] **Step 1: Move scripts into `scripts/`**
  Use `git mv login_userbot.py scripts/login_userbot.py` and `git mv reset_dashboard_login.py scripts/reset_dashboard_login.py`.
- [ ] **Step 2: Ensure scripts handle python path properly**
  Check `scripts/login_userbot.py` and `scripts/reset_dashboard_login.py` to ensure `sys.path.insert(0, ...)` is present so root imports (`runtime_env`, `secret_store`, `database`) continue resolving cleanly when executed from `scripts/` or root.
- [ ] **Step 3: Move documentation into `docs/`**
  Use `git mv START_HERE_AI_AGENT.md docs/START_HERE_AI_AGENT.md`, `git mv TEST_INFRA.md docs/TEST_INFRA.md`, `git mv TEST_READY.md docs/TEST_READY.md`, `git mv IMPLEMENTATION_CHANGES.md docs/IMPLEMENTATION_CHANGES.md`.

---

### Task 4: Antigravity Multi-Agent Guidelines & State Safety Documentation
**Files:**
- Create: `docs/ANTIGRAVITY_AGENT_GUIDELINES.md`

- [ ] **Step 1: Write `docs/ANTIGRAVITY_AGENT_GUIDELINES.md`**
  Define clear operating rules for Antigravity AI agents:
  1. Brain state persistence (`.gemini/antigravity/brain/<conv-id>/task.md`) so subagents never lose context.
  2. Pre-change test verification before code edits.
  3. Karpathy surgical edits rule.
  4. Post-change test suite verification (all 578 tests must pass).
  5. Git cleanliness: never push secrets, credentials, or agent logs to GitHub.

---

### Task 5: End-to-End Regression Testing & Final Verification
**Files:**
- Test execution across entire codebase

- [ ] **Step 1: Run complete test suite**
  Execute `.venv\Scripts\pytest.exe -q` and verify all 578 tests pass.
- [ ] **Step 2: Verify `scripts/reset_dashboard_login.py --help`**
  Ensure the relocated script runs without import errors.
- [ ] **Step 3: Verify `git status`**
  Check that the repository is clean, professional, and free of untracked junk.
