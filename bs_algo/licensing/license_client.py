"""Firebase Auth + Firestore REST API client for licensing."""

import logging
from datetime import datetime, timezone

import requests

from bs_algo.licensing.firebase_config import (
    AUTH_REFRESH_URL,
    AUTH_SIGN_IN_URL,
    AUTH_SIGN_UP_URL,
    FIRESTORE_BASE_URL,
)

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Friendly error messages for common Firebase Auth error codes
# ---------------------------------------------------------------------------
_FRIENDLY_ERRORS = {
    "EMAIL_EXISTS": "An account with this email already exists.",
    "INVALID_EMAIL": "Please enter a valid email address.",
    "WEAK_PASSWORD": "Password is too weak — use at least 6 characters.",
    "EMAIL_NOT_FOUND": "No account found with this email.",
    "INVALID_LOGIN_CREDENTIALS": "Incorrect email or password.",
    "USER_DISABLED": "This account has been disabled. Contact support.",
    "TOO_MANY_ATTEMPTS_TRY_LATER": "Too many attempts. Please try again later.",
}


class LicenseClient:
    """Thin client around Firebase Auth REST + Firestore REST APIs.

    Uses only the ``requests`` library — no firebase-admin SDK.
    """

    def __init__(self):
        self.id_token: str | None = None
        self.refresh_token: str | None = None
        self.uid: str | None = None
        self.email: str | None = None

    # ------------------------------------------------------------------
    # Auth helpers
    # ------------------------------------------------------------------

    def _auth_headers(self) -> dict:
        """Return Authorization + Content-Type headers."""
        return {
            "Authorization": f"Bearer {self.id_token}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _friendly_error(firebase_error: str) -> str:
        """Map a Firebase error code to a user-friendly message."""
        return _FRIENDLY_ERRORS.get(
            firebase_error, f"Authentication error: {firebase_error}"
        )

    # ------------------------------------------------------------------
    # Auth methods
    # ------------------------------------------------------------------

    def register(self, name: str, email: str, password: str) -> dict:
        """Create a Firebase Auth account and an initial Firestore profile."""
        try:
            resp = requests.post(
                AUTH_SIGN_UP_URL,
                json={
                    "email": email,
                    "password": password,
                    "returnSecureToken": True,
                },
                timeout=15,
            )
            data = resp.json()

            if "error" in data:
                code = data["error"].get("message", "UNKNOWN_ERROR")
                return {"ok": False, "message": self._friendly_error(code), "uid": None}

            self.id_token = data["idToken"]
            self.refresh_token = data["refreshToken"]
            self.uid = data["localId"]
            self.email = email

            # Create the Firestore user profile
            self._create_user_profile(name, email)

            return {"ok": True, "message": "Account created successfully.", "uid": self.uid}

        except requests.RequestException as exc:
            log.exception("register() network error")
            return {"ok": False, "message": f"Network error: {exc}", "uid": None}

    def login(self, email: str, password: str) -> dict:
        """Sign in via Firebase Auth REST API."""
        try:
            resp = requests.post(
                AUTH_SIGN_IN_URL,
                json={
                    "email": email,
                    "password": password,
                    "returnSecureToken": True,
                },
                timeout=15,
            )
            data = resp.json()

            if "error" in data:
                code = data["error"].get("message", "UNKNOWN_ERROR")
                return {"ok": False, "message": self._friendly_error(code), "uid": None}

            self.id_token = data["idToken"]
            self.refresh_token = data["refreshToken"]
            self.uid = data["localId"]
            self.email = email

            return {"ok": True, "message": "Logged in successfully.", "uid": self.uid}

        except requests.RequestException as exc:
            log.exception("login() network error")
            return {"ok": False, "message": f"Network error: {exc}", "uid": None}

    def refresh_id_token(self, refresh_token: str) -> dict:
        """Refresh an expired ID token."""
        try:
            resp = requests.post(
                AUTH_REFRESH_URL,
                json={"grant_type": "refresh_token", "refresh_token": refresh_token},
                timeout=15,
            )
            data = resp.json()

            if "error" in data:
                code = data["error"].get("message", "UNKNOWN_ERROR")
                return {"ok": False, "message": self._friendly_error(code)}

            self.id_token = data["id_token"]
            self.refresh_token = data["refresh_token"]
            return {"ok": True, "message": "Token refreshed."}

        except requests.RequestException as exc:
            log.exception("refresh_id_token() network error")
            return {"ok": False, "message": f"Network error: {exc}"}

    # ------------------------------------------------------------------
    # Firestore helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_firestore_doc(doc: dict) -> dict:
        """Convert a Firestore REST document to a flat Python dict."""

        def _parse_value(val: dict):
            if "stringValue" in val:
                return val["stringValue"]
            if "integerValue" in val:
                return int(val["integerValue"])
            if "doubleValue" in val:
                return float(val["doubleValue"])
            if "booleanValue" in val:
                return val["booleanValue"]
            if "nullValue" in val:
                return None
            if "timestampValue" in val:
                return val["timestampValue"]
            if "arrayValue" in val:
                items = val["arrayValue"].get("values", [])
                return [_parse_value(v) for v in items]
            if "mapValue" in val:
                fields = val["mapValue"].get("fields", {})
                return {k: _parse_value(v) for k, v in fields.items()}
            return None

        fields = doc.get("fields", {})
        return {k: _parse_value(v) for k, v in fields.items()}

    # ------------------------------------------------------------------
    # Firestore user-profile methods
    # ------------------------------------------------------------------

    def _create_user_profile(self, name: str, email: str) -> None:
        """Create the initial ``/users/{uid}`` Firestore document."""
        now = datetime.now(timezone.utc).isoformat()

        body = {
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
                "created_at": {"timestampValue": now},
                "downloaded_at": {"nullValue": None},
                "last_login": {"timestampValue": now},
                "deleted": {"booleanValue": False},
                "deleted_at": {"nullValue": None},
            }
        }

        url = f"{FIRESTORE_BASE_URL}/users?documentId={self.uid}"
        try:
            resp = requests.post(url, headers=self._auth_headers(), json=body, timeout=15)
            if resp.status_code >= 400:
                log.error("Failed to create user profile: %s", resp.text)
        except requests.RequestException:
            log.exception("_create_user_profile() network error")

    def get_user_profile(self) -> dict | None:
        """Read ``/users/{uid}`` and return a flat dict, or None on failure."""
        url = f"{FIRESTORE_BASE_URL}/users/{self.uid}"
        try:
            resp = requests.get(url, headers=self._auth_headers(), timeout=15)
            if resp.status_code >= 400:
                log.error("get_user_profile failed: %s", resp.text)
                return None
            return self._parse_firestore_doc(resp.json())
        except requests.RequestException:
            log.exception("get_user_profile() network error")
            return None

    def update_last_login(self) -> None:
        """Patch the ``last_login`` timestamp on the user document."""
        now = datetime.now(timezone.utc).isoformat()
        url = (
            f"{FIRESTORE_BASE_URL}/users/{self.uid}"
            "?updateMask.fieldPaths=last_login"
        )
        body = {"fields": {"last_login": {"timestampValue": now}}}
        try:
            resp = requests.patch(url, headers=self._auth_headers(), json=body, timeout=15)
            if resp.status_code >= 400:
                log.error("update_last_login failed: %s", resp.text)
        except requests.RequestException:
            log.exception("update_last_login() network error")

    # ------------------------------------------------------------------
    # Device management
    # ------------------------------------------------------------------

    def register_device(self, fingerprint: str, device_name: str) -> dict:
        """Register a device, dedup by fingerprint, enforce max-2 limit.

        Returns ``{"ok": True/False, "devices_used": N, "devices_max": 2}``.
        """
        base = f"{FIRESTORE_BASE_URL}/devices/{self.uid}/active_devices"
        headers = self._auth_headers()
        now = datetime.now(timezone.utc).isoformat()

        try:
            # --- Fetch user profile to check role ----------------------
            profile = self.get_user_profile()
            is_admin = profile is not None and profile.get("role") == "admin"
            max_devices = 999 if is_admin else 2

            # --- List existing devices ---------------------------------
            resp = requests.get(base, headers=headers, timeout=15)
            existing_docs = []
            if resp.status_code < 400:
                existing_docs = resp.json().get("documents", [])

            # Check for duplicate fingerprint
            for doc in existing_docs:
                parsed = self._parse_firestore_doc(doc)
                if parsed.get("fingerprint") == fingerprint:
                    # Update last_seen on existing device
                    doc_path = doc["name"].split("/documents/")[-1]
                    patch_url = (
                        f"{FIRESTORE_BASE_URL}/{doc_path}"
                        "?updateMask.fieldPaths=last_seen"
                    )
                    patch_body = {"fields": {"last_seen": {"timestampValue": now}}}
                    requests.patch(patch_url, headers=headers, json=patch_body, timeout=15)
                    return {
                        "ok": True,
                        "devices_used": len(existing_docs),
                        "devices_max": max_devices,
                    }

            # --- Enforce device limit ----------------------------------
            if len(existing_docs) >= max_devices:
                return {
                    "ok": False,
                    "devices_used": len(existing_docs),
                    "devices_max": max_devices,
                }

            # --- Create new device doc ---------------------------------
            body = {
                "fields": {
                    "fingerprint": {"stringValue": fingerprint},
                    "device_name": {"stringValue": device_name},
                    "activated_at": {"timestampValue": now},
                    "last_seen": {"timestampValue": now},
                }
            }
            resp = requests.post(base, headers=headers, json=body, timeout=15)
            if resp.status_code >= 400:
                log.error("register_device create failed: %s", resp.text)
                return {
                    "ok": False,
                    "devices_used": len(existing_docs),
                    "devices_max": max_devices,
                }

            new_count = len(existing_docs) + 1

            # Set downloaded_at on first activation
            if new_count == 1:
                patch_url = (
                    f"{FIRESTORE_BASE_URL}/users/{self.uid}"
                    "?updateMask.fieldPaths=downloaded_at"
                )
                patch_body = {"fields": {"downloaded_at": {"timestampValue": now}}}
                requests.patch(patch_url, headers=headers, json=patch_body, timeout=15)

            return {"ok": True, "devices_used": new_count, "devices_max": max_devices}

        except requests.RequestException as exc:
            log.exception("register_device() network error")
            return {"ok": False, "devices_used": 0, "devices_max": 2}
