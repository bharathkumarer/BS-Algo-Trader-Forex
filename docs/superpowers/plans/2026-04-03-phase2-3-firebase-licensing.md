# Phase 2+3: Firebase Backend + Licensing Client — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add user authentication, licensing, plan enforcement, and activation screen to BS Algo Trader using Firebase Auth + Firestore.

**Architecture:**
- Firebase Auth REST API for login/register (no SDK needed in .exe)
- Firestore REST API for reading user plan data (using ID token)
- firebase-admin SDK for admin operations (runs locally on admin's machine only)
- Machine-key Fernet encryption for caching tokens locally
- License gate singleton enforces plan restrictions in signal_manager and app.py

**Tech Stack:** Python 3.12, FastAPI, Firebase Auth REST API, Firestore REST API, requests library, cryptography (Fernet)

**Spec:** `docs/superpowers/specs/2026-04-03-licensing-admin-production-design.md` — Sections 3, 4

**Firebase Config:**
- projectId: bs-algo-trader
- apiKey: AIzaSyA-JN95S471AEACsVjqEgDxGmYtVz3yzbi
- authDomain: bs-algo-trader.firebaseapp.com

---

### Task 1: Create firebase_config.py

**Files:**
- Create: `bs_algo/licensing/__init__.py`
- Create: `bs_algo/licensing/firebase_config.py`

- [ ] **Step 1: Create the licensing package**

Create `bs_algo/licensing/__init__.py` (empty file).

Create `bs_algo/licensing/firebase_config.py`:

```python
"""Firebase project configuration — public config only, no secrets."""

FIREBASE_API_KEY = "AIzaSyA-JN95S471AEACsVjqEgDxGmYtVz3yzbi"
FIREBASE_PROJECT_ID = "bs-algo-trader"
FIREBASE_AUTH_DOMAIN = "bs-algo-trader.firebaseapp.com"

# Firebase Auth REST API endpoints
AUTH_SIGN_UP_URL = f"https://identitytoolkit.googleapis.com/v1/accounts:signUp?key={FIREBASE_API_KEY}"
AUTH_SIGN_IN_URL = f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={FIREBASE_API_KEY}"
AUTH_REFRESH_URL = f"https://securetoken.googleapis.com/v1/token?key={FIREBASE_API_KEY}"
AUTH_RESET_PASSWORD_URL = f"https://identitytoolkit.googleapis.com/v1/accounts:sendOobCode?key={FIREBASE_API_KEY}"

# Firestore REST API base
FIRESTORE_BASE_URL = f"https://firestore.googleapis.com/v1/projects/{FIREBASE_PROJECT_ID}/databases/(default)/documents"
```

- [ ] **Step 2: Verify import**

Run: `cd "C:\Users\Bhara\OneDrive\Documents\Test SM\VS1 - new try - index" && python -c "from bs_algo.licensing.firebase_config import FIREBASE_PROJECT_ID; print(FIREBASE_PROJECT_ID)"`

Expected: `bs-algo-trader`

- [ ] **Step 3: Commit**

```bash
git add bs_algo/licensing/
git commit -m "feat: add Firebase config for licensing system"
```

---

### Task 2: Create device_fingerprint.py

**Files:**
- Create: `bs_algo/licensing/device_fingerprint.py`

- [ ] **Step 1: Create device fingerprint module**

```python
"""Generate a stable hardware fingerprint for device identification."""

import hashlib
import subprocess
import platform
import logging

logger = logging.getLogger("bs_algo.licensing")


def _wmi_query(wmi_class: str, field: str) -> str:
    """Query Windows WMI for a hardware identifier."""
    try:
        result = subprocess.check_output(
            f"wmic path {wmi_class} get {field}",
            shell=True, text=True, timeout=5, stderr=subprocess.DEVNULL,
        )
        lines = [l.strip() for l in result.strip().split("\n") if l.strip() and l.strip() != field]
        return lines[0] if lines else ""
    except Exception:
        return ""


def get_fingerprint() -> str:
    """Generate stable SHA256 hash of hardware identifiers."""
    parts = []

    # Motherboard serial (skip if blank / generic placeholder)
    mb = _wmi_query("Win32_BaseBoard", "SerialNumber")
    if mb and mb.strip() not in ("", "To be filled by O.E.M.", "Default string", "None"):
        parts.append(mb.strip())

    # CPU ID (stable, always present on Windows)
    cpu = _wmi_query("Win32_Processor", "ProcessorId")
    if cpu:
        parts.append(cpu.strip())

    # Primary disk serial only (Index=0 to avoid external drive changes)
    disk = _wmi_query("Win32_DiskDrive WHERE Index=0", "SerialNumber")
    if disk:
        parts.append(disk.strip())

    # Fallback: if fewer than 2 valid parts, add hostname for uniqueness
    if len([p for p in parts if p]) < 2:
        parts.append(platform.node())

    raw = "|".join(p or "" for p in parts)
    fingerprint = hashlib.sha256(raw.encode()).hexdigest()
    logger.debug(f"Device fingerprint: {fingerprint[:16]}...")
    return fingerprint


def get_device_name() -> str:
    """Return a human-readable device name."""
    return platform.node()
```

- [ ] **Step 2: Test fingerprint generation**

Run: `cd "C:\Users\Bhara\OneDrive\Documents\Test SM\VS1 - new try - index" && python -c "from bs_algo.licensing.device_fingerprint import get_fingerprint, get_device_name; print(f'Fingerprint: {get_fingerprint()[:16]}...'); print(f'Device: {get_device_name()}')"`

Expected: A hex string and your computer name.

- [ ] **Step 3: Commit**

```bash
git add bs_algo/licensing/device_fingerprint.py
git commit -m "feat: add device fingerprint for license device management"
```

---

### Task 3: Create license_client.py

**Files:**
- Create: `bs_algo/licensing/license_client.py`

This is the core module that talks to Firebase Auth REST API and Firestore REST API. No firebase-admin SDK needed.

- [ ] **Step 1: Create license_client.py**

```python
"""Firebase Auth + Firestore REST API client for licensing."""

import requests
import logging
from datetime import datetime
from typing import Optional

from bs_algo.licensing.firebase_config import (
    AUTH_SIGN_UP_URL, AUTH_SIGN_IN_URL, AUTH_REFRESH_URL,
    FIRESTORE_BASE_URL, FIREBASE_PROJECT_ID,
)

logger = logging.getLogger("bs_algo.licensing")


class LicenseClient:
    """Handles all Firebase communication for licensing."""

    def __init__(self):
        self.id_token: Optional[str] = None
        self.refresh_token: Optional[str] = None
        self.uid: Optional[str] = None
        self.email: Optional[str] = None

    # ── Firebase Auth ──

    def register(self, name: str, email: str, password: str) -> dict:
        """Register a new user with Firebase Auth + create Firestore profile."""
        try:
            # Create Firebase Auth account
            resp = requests.post(AUTH_SIGN_UP_URL, json={
                "email": email,
                "password": password,
                "returnSecureToken": True,
            }, timeout=15)
            data = resp.json()

            if "error" in data:
                msg = data["error"].get("message", "Registration failed")
                return {"ok": False, "message": self._friendly_error(msg)}

            self.id_token = data["idToken"]
            self.refresh_token = data["refreshToken"]
            self.uid = data["localId"]
            self.email = email

            # Create Firestore user profile
            self._create_user_profile(name, email)

            return {"ok": True, "uid": self.uid, "email": email}
        except requests.ConnectionError:
            return {"ok": False, "message": "No internet connection"}
        except Exception as e:
            logger.error(f"Registration error: {e}", exc_info=True)
            return {"ok": False, "message": str(e)}

    def login(self, email: str, password: str) -> dict:
        """Login with Firebase Auth."""
        try:
            resp = requests.post(AUTH_SIGN_IN_URL, json={
                "email": email,
                "password": password,
                "returnSecureToken": True,
            }, timeout=15)
            data = resp.json()

            if "error" in data:
                msg = data["error"].get("message", "Login failed")
                return {"ok": False, "message": self._friendly_error(msg)}

            self.id_token = data["idToken"]
            self.refresh_token = data["refreshToken"]
            self.uid = data["localId"]
            self.email = email

            return {"ok": True, "uid": self.uid, "email": email}
        except requests.ConnectionError:
            return {"ok": False, "message": "No internet connection"}
        except Exception as e:
            logger.error(f"Login error: {e}", exc_info=True)
            return {"ok": False, "message": str(e)}

    def refresh_id_token(self, refresh_token: str) -> dict:
        """Refresh an expired ID token using the refresh token."""
        try:
            resp = requests.post(AUTH_REFRESH_URL, json={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            }, timeout=15)
            data = resp.json()

            if "error" in data:
                return {"ok": False, "message": "Session expired — please login again"}

            self.id_token = data.get("id_token")
            self.refresh_token = data.get("refresh_token", refresh_token)
            self.uid = data.get("user_id")
            return {"ok": True}
        except requests.ConnectionError:
            return {"ok": False, "message": "No internet connection"}
        except Exception as e:
            return {"ok": False, "message": str(e)}

    # ── Firestore operations ──

    def get_user_profile(self) -> Optional[dict]:
        """Read the current user's profile from Firestore."""
        if not self.id_token or not self.uid:
            return None
        try:
            url = f"{FIRESTORE_BASE_URL}/users/{self.uid}"
            resp = requests.get(url, headers=self._auth_headers(), timeout=10)
            if resp.status_code == 404:
                return None
            if resp.status_code != 200:
                logger.warning(f"Firestore read failed: {resp.status_code}")
                return None
            return self._parse_firestore_doc(resp.json())
        except Exception as e:
            logger.error(f"Get profile error: {e}")
            return None

    def _create_user_profile(self, name: str, email: str):
        """Create initial Firestore user profile (free plan)."""
        now = datetime.utcnow().isoformat() + "Z"
        doc = {
            "fields": {
                "name": {"stringValue": name},
                "email": {"stringValue": email},
                "role": {"stringValue": "user"},
                "plan": {"stringValue": "free"},
                "plan_status": {"stringValue": "active"},
                "plan_expiry": {"nullValue": None},
                "plan_price": {"integerValue": "0"},
                "selected_indices": {"arrayValue": {"values": []}},
                "license_key": {"nullValue": None},
                "created_at": {"stringValue": now},
                "downloaded_at": {"nullValue": None},
                "last_login": {"stringValue": now},
                "deleted": {"booleanValue": False},
                "deleted_at": {"nullValue": None},
            }
        }
        url = f"{FIRESTORE_BASE_URL}/users?documentId={self.uid}"
        resp = requests.post(url, json=doc, headers=self._auth_headers(), timeout=10)
        if resp.status_code not in (200, 201):
            logger.error(f"Create profile failed: {resp.status_code} {resp.text}")

    def update_last_login(self):
        """Update last_login timestamp."""
        if not self.id_token or not self.uid:
            return
        now = datetime.utcnow().isoformat() + "Z"
        url = f"{FIRESTORE_BASE_URL}/users/{self.uid}?updateMask.fieldPaths=last_login"
        doc = {"fields": {"last_login": {"stringValue": now}}}
        try:
            requests.patch(url, json=doc, headers=self._auth_headers(), timeout=5)
        except Exception:
            pass

    def register_device(self, fingerprint: str, device_name: str) -> dict:
        """Register a device for this user. Max 2 for regular users."""
        if not self.id_token or not self.uid:
            return {"ok": False, "message": "Not logged in"}
        try:
            # Check existing devices
            devices_url = f"{FIRESTORE_BASE_URL}/devices/{self.uid}/active_devices"
            resp = requests.get(devices_url, headers=self._auth_headers(), timeout=10)

            existing_devices = []
            if resp.status_code == 200:
                data = resp.json()
                existing_devices = data.get("documents", [])

            # Check if this fingerprint already registered
            for dev in existing_devices:
                fields = dev.get("fields", {})
                if fields.get("fingerprint", {}).get("stringValue") == fingerprint:
                    # Update last_seen and return OK
                    dev_path = dev["name"].split("/documents/")[-1]
                    update_url = f"{FIRESTORE_BASE_URL}/{dev_path}?updateMask.fieldPaths=last_seen"
                    now = datetime.utcnow().isoformat() + "Z"
                    requests.patch(update_url, json={"fields": {"last_seen": {"stringValue": now}}},
                                   headers=self._auth_headers(), timeout=5)
                    return {"ok": True, "devices_used": len(existing_devices), "devices_max": 2}

            # Check device limit (skip for admins)
            profile = self.get_user_profile()
            role = profile.get("role", "user") if profile else "user"
            if role == "user" and len(existing_devices) >= 2:
                return {"ok": False, "message": "Maximum 2 devices reached. Deactivate a device first.",
                        "devices_used": len(existing_devices), "devices_max": 2}

            # Register new device
            now = datetime.utcnow().isoformat() + "Z"
            device_doc = {
                "fields": {
                    "fingerprint": {"stringValue": fingerprint},
                    "device_name": {"stringValue": device_name},
                    "activated_at": {"stringValue": now},
                    "last_seen": {"stringValue": now},
                }
            }
            create_url = f"{FIRESTORE_BASE_URL}/devices/{self.uid}/active_devices"
            resp = requests.post(create_url, json=device_doc, headers=self._auth_headers(), timeout=10)

            if resp.status_code in (200, 201):
                # Set downloaded_at if first device
                if not existing_devices:
                    dl_url = f"{FIRESTORE_BASE_URL}/users/{self.uid}?updateMask.fieldPaths=downloaded_at"
                    requests.patch(dl_url, json={"fields": {"downloaded_at": {"stringValue": now}}},
                                   headers=self._auth_headers(), timeout=5)
                return {"ok": True, "devices_used": len(existing_devices) + 1, "devices_max": 2}
            else:
                return {"ok": False, "message": "Failed to register device"}
        except requests.ConnectionError:
            return {"ok": False, "message": "No internet connection"}
        except Exception as e:
            logger.error(f"Register device error: {e}", exc_info=True)
            return {"ok": False, "message": str(e)}

    # ── Helpers ──

    def _auth_headers(self) -> dict:
        return {"Authorization": f"Bearer {self.id_token}", "Content-Type": "application/json"}

    @staticmethod
    def _parse_firestore_doc(doc: dict) -> dict:
        """Convert Firestore REST API document to a flat dict."""
        fields = doc.get("fields", {})
        result = {}
        for key, val in fields.items():
            if "stringValue" in val:
                result[key] = val["stringValue"]
            elif "integerValue" in val:
                result[key] = int(val["integerValue"])
            elif "doubleValue" in val:
                result[key] = float(val["doubleValue"])
            elif "booleanValue" in val:
                result[key] = val["booleanValue"]
            elif "nullValue" in val:
                result[key] = None
            elif "arrayValue" in val:
                arr = val["arrayValue"].get("values", [])
                result[key] = [v.get("stringValue", "") for v in arr]
            elif "timestampValue" in val:
                result[key] = val["timestampValue"]
            else:
                result[key] = str(val)
        return result

    @staticmethod
    def _friendly_error(firebase_error: str) -> str:
        """Convert Firebase error codes to user-friendly messages."""
        errors = {
            "EMAIL_EXISTS": "An account with this email already exists",
            "INVALID_EMAIL": "Invalid email address",
            "WEAK_PASSWORD": "Password must be at least 6 characters",
            "EMAIL_NOT_FOUND": "No account found with this email",
            "INVALID_PASSWORD": "Incorrect password",
            "INVALID_LOGIN_CREDENTIALS": "Incorrect email or password",
            "USER_DISABLED": "This account has been disabled",
            "TOO_MANY_ATTEMPTS_TRY_LATER": "Too many failed attempts. Try again later.",
        }
        return errors.get(firebase_error, firebase_error)
```

- [ ] **Step 2: Test basic connectivity**

Run:
```bash
cd "C:\Users\Bhara\OneDrive\Documents\Test SM\VS1 - new try - index" && python -c "
from bs_algo.licensing.license_client import LicenseClient
client = LicenseClient()
print('LicenseClient created OK')
print('Auth URL:', client._auth_headers())
"
```

Expected: No import errors.

- [ ] **Step 3: Commit**

```bash
git add bs_algo/licensing/license_client.py
git commit -m "feat: add Firebase license client (auth + firestore REST API)"
```

---

### Task 4: Create license_cache.py

**Files:**
- Create: `bs_algo/licensing/license_cache.py`

Uses the same Fernet encryption pattern as `bs_algo/config/account_manager.py`.

- [ ] **Step 1: Create license cache module**

```python
"""Encrypted local cache for offline license validation grace period."""

import json
import os
import logging
import base64
import platform
from datetime import datetime, timedelta
from pathlib import Path
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

logger = logging.getLogger("bs_algo.licensing")

CACHE_FILE = "data/license_cache.enc"
GRACE_PERIOD_DAYS = 3


def _get_cache_key() -> bytes:
    """Machine-specific encryption key (same pattern as account_manager.py)."""
    machine_id = f"{platform.node()}:{platform.machine()}:{os.getlogin()}"
    salt = machine_id.encode("utf-8")
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=480000,
    )
    return base64.urlsafe_b64encode(kdf.derive(b"bs_algo_license_cache_v1"))


def save_cache(data: dict):
    """Save license validation result to encrypted cache."""
    try:
        data["validated_at"] = datetime.utcnow().isoformat()
        raw = json.dumps(data).encode("utf-8")
        fernet = Fernet(_get_cache_key())
        encrypted = fernet.encrypt(raw)
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE, "wb") as f:
            f.write(encrypted)
        logger.debug("License cache saved")
    except Exception as e:
        logger.warning(f"Failed to save license cache: {e}")


def load_cache() -> dict | None:
    """Load cached license data. Returns None if missing, expired, or corrupt."""
    if not os.path.exists(CACHE_FILE):
        return None
    try:
        with open(CACHE_FILE, "rb") as f:
            encrypted = f.read()
        fernet = Fernet(_get_cache_key())
        raw = fernet.decrypt(encrypted)
        data = json.loads(raw.decode("utf-8"))

        # Check grace period
        validated_at = datetime.fromisoformat(data.get("validated_at", ""))
        if datetime.utcnow() - validated_at > timedelta(days=GRACE_PERIOD_DAYS):
            logger.info("License cache expired (grace period exceeded)")
            return None

        logger.debug("License cache loaded (valid)")
        return data
    except Exception as e:
        logger.warning(f"Failed to load license cache: {e}")
        return None


def clear_cache():
    """Delete the cached license file."""
    try:
        if os.path.exists(CACHE_FILE):
            os.remove(CACHE_FILE)
            logger.debug("License cache cleared")
    except Exception:
        pass
```

- [ ] **Step 2: Test cache round-trip**

Run:
```bash
cd "C:\Users\Bhara\OneDrive\Documents\Test SM\VS1 - new try - index" && python -c "
from bs_algo.licensing.license_cache import save_cache, load_cache, clear_cache
save_cache({'plan': 'free', 'email': 'test@test.com'})
data = load_cache()
print('Cache loaded:', data)
clear_cache()
data2 = load_cache()
print('After clear:', data2)
"
```

Expected: First load shows the data, second shows None.

- [ ] **Step 3: Commit**

```bash
git add bs_algo/licensing/license_cache.py
git commit -m "feat: add encrypted license cache for offline grace period"
```

---

### Task 5: Create license_gate.py

**Files:**
- Create: `bs_algo/licensing/license_gate.py`

This is the singleton that enforces plan restrictions across the app.

- [ ] **Step 1: Create license gate module**

```python
"""License gate — enforces plan restrictions across the app.

Usage:
    from bs_algo.licensing.license_gate import license_gate

    if license_gate.is_read_only():
        # block trading endpoints

    allowed = license_gate.get_allowed_indices()
"""

import logging
from typing import Optional

logger = logging.getLogger("bs_algo.licensing")

# All supported indices
ALL_INDICES = ["NIFTY 50", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"]


class LicenseGate:
    """Singleton that holds current license state and enforces restrictions."""

    def __init__(self):
        self.plan: str = "free"
        self.plan_status: Optional[str] = None
        self.role: str = "user"
        self.email: Optional[str] = None
        self.expiry: Optional[str] = None
        self.indices_allowed: list[str] = list(ALL_INDICES)  # free = all indices (paper only)
        self.live_trading: bool = False
        self.logged_in: bool = False
        self._read_only: bool = False

    def update(self, profile: dict):
        """Update gate state from a user profile dict."""
        self.plan = profile.get("plan", "free") or "free"
        self.plan_status = profile.get("plan_status")
        self.role = profile.get("role", "user")
        self.email = profile.get("email")
        self.expiry = profile.get("plan_expiry")
        self.logged_in = True

        # Determine if read-only (expired/revoked)
        if self.role in ("super_admin", "admin"):
            self._read_only = False
            self.live_trading = True
            self.indices_allowed = list(ALL_INDICES)
            return

        if self.plan_status in ("expired", "revoked"):
            self._read_only = True
            self.live_trading = False
            self.indices_allowed = []
            return

        self._read_only = False

        # Plan-based restrictions
        if self.plan == "free":
            self.live_trading = False
            self.indices_allowed = list(ALL_INDICES)  # all indices, paper only
        elif self.plan == "basic":
            self.live_trading = True
            selected = profile.get("selected_indices", [])
            self.indices_allowed = selected[:1] if selected else ["NIFTY 50"]
        elif self.plan == "essential":
            self.live_trading = True
            selected = profile.get("selected_indices", [])
            self.indices_allowed = selected[:2] if selected else ["NIFTY 50", "BANKNIFTY"]
        elif self.plan == "pro":
            self.live_trading = True
            selected = profile.get("selected_indices", [])
            self.indices_allowed = selected[:3] if selected else ["NIFTY 50", "BANKNIFTY", "FINNIFTY"]
        elif self.plan == "ultimate":
            self.live_trading = True
            self.indices_allowed = list(ALL_INDICES)

    def is_read_only(self) -> bool:
        """True if the user cannot trade (expired/revoked plan)."""
        return self._read_only

    def is_live_trading_allowed(self) -> bool:
        """True if user can switch to live mode."""
        return self.live_trading and not self._read_only

    def get_allowed_indices(self) -> list[str]:
        """Return list of index names user can trade."""
        if self._read_only:
            return []
        return self.indices_allowed

    def get_plan_display(self) -> str:
        """Return plan name for UI display."""
        if not self.logged_in:
            return ""
        display = self.plan.upper() if self.plan else "FREE"
        if self._read_only:
            display += " (EXPIRED)"
        return display

    def is_admin(self) -> bool:
        """True if user has admin or super_admin role."""
        return self.role in ("super_admin", "admin")

    def reset(self):
        """Reset gate to logged-out state."""
        self.__init__()


# Singleton instance — import this everywhere
license_gate = LicenseGate()
```

- [ ] **Step 2: Test gate behavior**

Run:
```bash
cd "C:\Users\Bhara\OneDrive\Documents\Test SM\VS1 - new try - index" && python -c "
from bs_algo.licensing.license_gate import license_gate

# Test free plan
license_gate.update({'plan': 'free', 'plan_status': 'active', 'role': 'user'})
print('Free - read_only:', license_gate.is_read_only())
print('Free - live:', license_gate.is_live_trading_allowed())
print('Free - indices:', license_gate.get_allowed_indices())

# Test expired
license_gate.update({'plan': 'pro', 'plan_status': 'expired', 'role': 'user'})
print('Expired - read_only:', license_gate.is_read_only())
print('Expired - indices:', license_gate.get_allowed_indices())

# Test admin
license_gate.update({'plan': 'free', 'plan_status': 'active', 'role': 'super_admin'})
print('Admin - live:', license_gate.is_live_trading_allowed())
print('Admin - read_only:', license_gate.is_read_only())
"
```

Expected:
- Free: read_only=False, live=False, indices=all 4
- Expired: read_only=True, indices=[]
- Admin: live=True, read_only=False

- [ ] **Step 3: Commit**

```bash
git add bs_algo/licensing/license_gate.py
git commit -m "feat: add license gate for plan enforcement"
```

---

### Task 6: Create Firestore security rules

**Files:**
- Create: `firebase/firestore.rules`

These rules must be deployed via Firebase Console (Rules tab in Firestore).

- [ ] **Step 1: Create rules file**

Create directory `firebase/` at project root, then create `firebase/firestore.rules`:

```
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {

    // Users: read own profile or admin reads all
    match /users/{uid} {
      allow read: if request.auth != null && (request.auth.uid == uid || isAdmin());
      allow create: if request.auth != null && request.auth.uid == uid;
      allow update: if request.auth != null && request.auth.uid == uid;
    }

    // Devices: read/write own devices or admin
    match /devices/{uid}/active_devices/{deviceId} {
      allow read, write: if request.auth != null && (request.auth.uid == uid || isAdmin());
    }

    // Plans: anyone can read (public pricing)
    match /plans/{planId} {
      allow read: if true;
      allow write: if request.auth != null && isAdmin();
    }

    // Invoices: admin only
    match /invoices/{invoiceId} {
      allow read: if request.auth != null && isAdmin();
      allow write: if request.auth != null && isAdmin();
    }

    // Support tickets: users create own, admin manages all
    match /support_tickets/{ticketId} {
      allow create: if request.auth != null;
      allow read, update, delete: if request.auth != null && isAdmin();
    }

    // App config: anyone reads, admin writes
    match /app_config/{docId} {
      allow read: if true;
      allow write: if request.auth != null && isAdmin();
    }

    // Admin audit log: admin reads, system writes
    match /admin_audit_log/{logId} {
      allow read: if request.auth != null && isAdmin();
      allow write: if request.auth != null && isAdmin();
    }

    // Counters: admin only
    match /counters/{counterId} {
      allow read, write: if request.auth != null && isAdmin();
    }

    // Helper function
    function isAdmin() {
      return get(/databases/$(database)/documents/users/$(request.auth.uid)).data.role in ['admin', 'super_admin'];
    }
  }
}
```

- [ ] **Step 2: Commit**

```bash
git add firebase/
git commit -m "feat: add Firestore security rules"
```

- [ ] **Step 3: Deploy rules to Firebase Console**

Manual step: Go to Firebase Console → Firestore Database → Rules tab → paste the rules content → click "Publish". (Or the implementer can note this needs to be done manually.)

---

### Task 7: Create activation screen + integrate into app startup

**Files:**
- Create: `bs_algo/web/templates/activation.html`
- Modify: `bs_algo/web/app.py` — add activation routes and license integration

- [ ] **Step 1: Create activation.html template**

Create the activation/login screen with Create Account, Login, and Activate with Key tabs. Should match the existing app's visual style (light/dark theme, same fonts/colors). Include:
- Create Account form: name, email, password, confirm password
- Login form: email, password
- Activate with Key form: email, license key
- Footer: "Can't access your account? Email support@bsalgo.com"
- Error/success message display
- Loading spinner during API calls

- [ ] **Step 2: Add activation API routes to app.py**

Add these routes to `app.py`:
- `GET /activation` — serves activation.html
- `POST /api/auth/register` — calls license_client.register()
- `POST /api/auth/login` — calls license_client.login()
- `POST /api/auth/logout` — clears local cache, resets gate
- `GET /api/auth/status` — returns current license gate state (plan, role, logged_in)

On successful login/register:
1. Call license_client.register_device() with fingerprint
2. Get user profile from Firestore
3. Update license_gate with profile
4. Save to license_cache
5. Redirect to dashboard

- [ ] **Step 3: Add license check middleware**

Add a startup check in `app.py` that:
- On app boot, tries to load cached credentials
- If cached: refresh token → validate → update gate
- If not cached or expired: redirect all non-activation routes to `/activation`
- Dashboard shows plan badge in sidebar
- Expired plan: show banner, disable trading endpoints

- [ ] **Step 4: Test the full flow**

Start the app, verify:
1. First launch shows activation screen
2. Create account works → redirects to dashboard with FREE badge
3. Logout → shows activation screen again
4. Login works → shows dashboard

- [ ] **Step 5: Commit**

```bash
git add bs_algo/web/templates/activation.html bs_algo/web/app.py
git commit -m "feat: add activation screen and license integration"
```

---

### Task 8: Seed initial admin account and plan data

**Files:**
- Create: `scripts/seed_firebase.py`

A one-time script to create the super_admin account and plan documents in Firestore.

- [ ] **Step 1: Create seed script**

Creates the plan documents (free, basic, essential, pro, ultimate) and sets up the first super_admin user. Uses Firebase Auth REST API to create the admin account, then Firestore REST API to set role to super_admin.

- [ ] **Step 2: Run seed script**

Run: `python scripts/seed_firebase.py`

This creates plans and the admin account in Firebase.

- [ ] **Step 3: Commit**

```bash
git add scripts/
git commit -m "feat: add Firebase seed script for plans and admin account"
```

---

## Phase 2+3 Complete Checklist

After all tasks:
- [ ] `bs_algo/licensing/` package exists with 5 modules
- [ ] Firebase config, device fingerprint, license client, cache, gate all working
- [ ] Firestore security rules deployed
- [ ] Activation screen shows on first launch
- [ ] Create account → free plan → paper trading
- [ ] Login works with existing account
- [ ] License gate enforces plan restrictions
- [ ] Offline grace period works (3 days)
- [ ] Plan badge shows in dashboard sidebar
- [ ] Admin account seeded in Firebase
