# Antigravity Multi-Agent Engineering & Safety Guidelines

These guidelines define standard operational procedures (SOP) for Google Antigravity agents working on the `Telegram_Deal_Bot` codebase to ensure **zero data loss**, **safe modifications**, and **strict security compliance**.

---

## 1. State Persistence & Zero Data Loss Principle

When using Antigravity subagents (`invoke_subagent`), each agent operates within its own conversation context. To ensure insights, decisions, and task progression are never lost:

1. **Artifact-First Memory**:
   - Maintain a centralized `task.md` tracking artifact in the conversation artifact directory:
     `<appDataDir>\brain\<conversation-id>\task.md`
   - Use `- [ ]` and `- [x]` markdown checklists. Subagents must update this artifact upon completing each phase.
2. **Permanent Repository Documentation**:
   - Architectural designs and decisions belong in:
     `docs/superpowers/specs/YYYY-MM-DD-<topic>-design.md`
   - Implementation plans belong in:
     `docs/superpowers/plans/YYYY-MM-DD-<topic>.md`
3. **No Unchecked In-Memory Handoffs**:
   - When delegating work to a subagent, provide full file paths, explicit function signatures, and clear success criteria in the dispatch prompt. Never rely on implicit context.

---

## 2. Safe Code Modification Workflow

Every Antigravity agent modifying code must follow the **Karpathy Guidelines** and **Ponytail Simplicity Rules**:

```mermaid
flowchart TD
    A["1. Baseline Verification<br/>(.venv\\Scripts\\pytest.exe)"] --> B{"Tests Pass?"}
    B -- No --> C["Stop & Investigate<br/>Do not edit code yet"]
    B -- Yes --> D["2. Plan Minimal Change<br/>(Ponytail & Karpathy)"]
    D --> E["3. Surgical Implementation<br/>(Touch only needed lines)"]
    E --> F["4. Regression Verification<br/>(.venv\\Scripts\\pytest.exe)"]
    F --> G{"All 578 Tests Pass?"}
    G -- No --> E
    G -- Yes --> H["5. Git Status Inspection<br/>(Clean diff, no secrets)"]
```

### Core Execution Rules:
1. **Pre-Change Test Verification**:
   - Always run `.venv\Scripts\pytest.exe -q` before modifying code. Confirm the baseline state.
2. **Surgical Edits (Karpathy Principle)**:
   - Edit only what is strictly necessary to satisfy the user's request.
   - Do not refactor adjacent code that is working.
   - Do not add speculative options, classes, or boilerplate.
3. **Simplicity First (Ponytail Principle)**:
   - The best code is code never written. Prefer reusing existing codebase helpers (`runtime_env`, `secret_store`, `db_manager`) over creating redundant abstractions.
4. **Verification Before Completion**:
   - Never announce completion without running verification commands and observing positive checkable output.
   - All 578 existing tests must remain green with zero regressions.

---

## 3. GitHub Leak Prevention & Git Hygiene

To protect production security and prevent accidental exposure on GitHub:

1. **Strictly Ignored Assets**:
   - Never stage or commit credentials: `.env`, `.env.*` (except `.env.example`).
   - Never stage session files: `*.session`, `*.session-journal`.
   - Never stage databases or logs: `*.db`, `*.db-wal`, `*.log`, `auth_audit.log`, `bot.log`.
   - Never stage local agent dumps or scratch: `.agents/`, `temp_media_frames/`, `temp_screenshots/`, `tmp/`.
2. **Pre-Commit Verification**:
   - Run `git status` before committing.
   - Verify that all staged files are intended product code or test files.
   - Run an automated check: `git check-ignore -v <path>` for any sensitive file to confirm `.gitignore` coverage.
3. **Production Guard Sentinel**:
   - Respect `.production` sentinel files in deployment environments. Never run interactive login scripts or unmasked credential tools on live production hosts.
