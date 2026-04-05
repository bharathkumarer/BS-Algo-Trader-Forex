# Phase 1: Sanity Cleanup — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the codebase production-ready by adding a version constant, gating debug endpoints, pinning dependencies, and cleaning up files.

**Architecture:** Minimal changes to existing files. Add version to `__init__.py`, wrap debug/demo endpoints in a config check, pin exact dependency versions, update `.gitignore`, and remove test artifacts.

**Tech Stack:** Python 3.12, FastAPI, existing settings_manager

**Spec:** `docs/superpowers/specs/2026-04-03-licensing-admin-production-design.md` — Section 7

---

### Task 1: Add version constant

**Files:**
- Modify: `bs_algo/__init__.py`

- [ ] **Step 1: Add version constant to `__init__.py`**

```python
"""BS Algo Trader — Automated options trading for Indian indices."""

__version__ = "1.0.0"
```

- [ ] **Step 2: Verify import works**

Run: `cd "C:\Users\Bhara\OneDrive\Documents\Test SM\VS1 - new try - index" && python -c "from bs_algo import __version__; print(__version__)"`

Expected: `1.0.0`

- [ ] **Step 3: Commit**

```bash
git add bs_algo/__init__.py
git commit -m "feat: add version constant v1.0.0"
```

---

### Task 2: Gate debug/demo endpoints behind debug_mode flag

**Files:**
- Modify: `bs_algo/web/app.py` (lines around 580, 686, 737, 769)
- Modify: `config/settings.json`

The `settings.json` already has `debug_force_market_open`. We add a `debug_mode` key (default `false`). All `/api/debug/*` and `/api/demo/*` endpoints check this flag and return 404 when disabled.

- [ ] **Step 1: Add `debug_mode` to settings.json**

Add `"debug_mode": false` to `config/settings.json` (near the existing `debug_force_market_open` key).

- [ ] **Step 2: Add debug gate helper in app.py**

Near the top of the `create_app()` function (after `state` is initialized), add a dependency function. Then wrap each debug/demo endpoint.

Find the section comment `# API — Demo Mode` (around line 577) and add a gate check at the start of each of these 4 functions:

For `api_demo_signal()` (line ~580), `api_demo_execute()` (line ~686), `api_demo_clear()` (line ~769), and `api_debug_force_position()` (line ~737):

Add this as the **first lines of each function body, BEFORE the `try:` block** (not inside `try:`). This is critical — if placed inside `try:`, the HTTPException gets caught by `except Exception` and returns 500 instead of 404.

Example for `api_demo_signal`:
```python
    async def api_demo_signal():
        """Inject a realistic demo signal for visual testing."""
        if not state.signal_manager.settings.get_setting("debug_mode", False):
            raise HTTPException(status_code=404, detail="Not Found")
        import random
        import uuid as _uuid
        try:
            ...
```

Apply the same pattern to all 4 endpoints — the gate check goes BEFORE `try:`, as the very first lines after the docstring.

This makes all 4 debug/demo endpoints return 404 in production (when `debug_mode` is false).

- [ ] **Step 3: Verify debug endpoints return 404**

Run the app and test:
```bash
cd "C:\Users\Bhara\OneDrive\Documents\Test SM\VS1 - new try - index"
python -c "
from fastapi.testclient import TestClient
from bs_algo.web.app import create_app
app = create_app()
client = TestClient(app)
r = client.post('/api/demo/signal')
print('Demo signal:', r.status_code)  # Should be 404
r2 = client.post('/api/debug/force_position')
print('Debug force:', r2.status_code)  # Should be 404
"
```

Expected: Both return 404.

- [ ] **Step 4: Verify debug endpoints work when enabled**

Temporarily set `debug_mode: true` in `config/settings.json`, re-run the test above.

Expected: Demo signal returns 200 (or other non-404 status).

Revert `debug_mode` back to `false` after testing.

- [ ] **Step 5: Commit**

```bash
git add bs_algo/web/app.py config/settings.json
git commit -m "feat: gate debug/demo endpoints behind debug_mode flag"
```

---

### Task 3: Pin dependency versions

**Files:**
- Modify: `requirements.txt`

Pin all dependencies to exact versions currently installed. This prevents unexpected breakage when rebuilding the .exe later.

- [ ] **Step 1: Get currently installed versions**

Run: `pip freeze | grep -iE "fastapi|uvicorn|pandas|numpy|mibian|smartapi|pyotp|cryptography|websockets|aiofiles|jinja2|python-multipart|pyinstaller"`

Note the exact versions shown.

- [ ] **Step 2: Update requirements.txt with pinned versions**

Replace the current `>=` pins with `==` pins using the exact versions from step 1. Also add `requests` (needed for Phase 3 licensing client). Example format:

```
fastapi==0.115.0
uvicorn==0.30.0
pandas==2.2.0
pandas_ta==0.3.14b
numpy==1.26.4
mibian==0.1.3
smartapi-python==1.4.2
pyotp==2.9.0
cryptography==42.0.0
websockets==12.0
aiofiles==23.2.1
jinja2==3.1.3
python-multipart==0.0.9
pyinstaller==6.3.0
requests==2.31.0
```

(Use the ACTUAL versions from `pip freeze` output — the above are examples.)

- [ ] **Step 3: Verify install works**

Run: `pip install -r requirements.txt`

Expected: All packages install without errors (already installed, so should be quick).

- [ ] **Step 4: Commit**

```bash
git add requirements.txt
git commit -m "chore: pin dependency versions for reproducible builds"
```

---

### Task 4: Update .gitignore

**Files:**
- Modify: `.gitignore`

Remove `*.spec` exclusion (we need to track `BS_Algo.spec` in Phase 6). Add `.env*` for safety. Add `.pytest_cache/`.

- [ ] **Step 1: Update .gitignore**

Replace the current `.gitignore` content with:

```
# Python
__pycache__/
*.py[cod]
*.egg-info/
dist/
build/
.pytest_cache/

# Data
data/
config/accounts.enc

# IDE
.vscode/
.idea/

# PyInstaller
*.manifest

# Environment
.env
.env.*

# OS
Thumbs.db
.DS_Store

# Superpowers
.superpowers/

# Logs
*.log

# Demo/test artifacts
demo_signals.csv
demo_signals.py
pine_scripts/
```

Key changes:
- Removed `*.spec` (need to track `BS_Algo.spec` later)
- Added `.pytest_cache/`
- Added `.env` and `.env.*`
- Added `demo_signals.csv`, `demo_signals.py`, `pine_scripts/`

**Production note:** `config/settings.json` has `debug_force_market_open: true` — this should be set to `false` before distributing to users (not part of this task, but important for production).

- [ ] **Step 2: Remove demo_signals.csv from tracking**

Run: `git rm --cached demo_signals.csv 2>/dev/null; echo "done"`

(This removes it from git tracking but keeps the local file.)

- [ ] **Step 3: Commit**

```bash
git add .gitignore
git commit -m "chore: update gitignore for production (allow .spec, exclude .env and demo files)"
```

---

### Task 5: Final verification

- [ ] **Step 1: Verify the app starts cleanly**

Run:
```bash
cd "C:\Users\Bhara\OneDrive\Documents\Test SM\VS1 - new try - index"
python -c "
from bs_algo import __version__
from bs_algo.web.app import create_app
app = create_app()
print(f'BS Algo Trader v{__version__} — app created OK')
"
```

Expected: `BS Algo Trader v1.0.0 — app created OK`

- [ ] **Step 2: Run existing tests (if any pass)**

Run: `cd "C:\Users\Bhara\OneDrive\Documents\Test SM\VS1 - new try - index" && python -m pytest tests/ -v --tb=short 2>&1 | head -30`

Note: Some tests may fail due to missing broker connection — that's expected. Just verify no import errors.

- [ ] **Step 3: Commit any remaining changes**

```bash
git status
# If any unstaged changes remain, stage and commit them
```

---

## Phase 1 Complete Checklist

After all tasks:
- [x] `bs_algo/__init__.py` has `__version__ = "1.0.0"`
- [x] Debug/demo endpoints return 404 when `debug_mode: false`
- [x] All dependencies pinned to exact versions in `requirements.txt`
- [x] `requests` added as dependency (needed for Phase 3)
- [x] `.gitignore` updated (allows .spec, excludes .env, demo files)
- [x] `demo_signals.csv` removed from git tracking
- [x] App starts and creates successfully
