"""Admin dashboard routes — user management, analytics, invoices, earnings."""

import csv
import io
import logging
import uuid
from datetime import datetime, timezone, timedelta

import requests
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from bs_algo.licensing.firebase_config import (
    AUTH_SIGN_UP_URL,
    FIREBASE_API_KEY,
    FIRESTORE_BASE_URL,
)
from bs_algo.licensing.license_gate import license_gate

logger = logging.getLogger("bs_algo.web.admin")


def _require_admin():
    """Raise 404 if the current user is not an admin."""
    if not license_gate.is_admin():
        raise HTTPException(status_code=404, detail="Not Found")


def _auth_headers(state) -> dict:
    """Return auth headers using the current license client's token."""
    client = state.license_client
    if client is None or client.id_token is None:
        raise HTTPException(status_code=404, detail="Not Found")
    return {
        "Authorization": f"Bearer {client.id_token}",
        "Content-Type": "application/json",
    }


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


def _firestore_string(val: str) -> dict:
    return {"stringValue": val}


def _firestore_int(val: int) -> dict:
    return {"integerValue": str(val)}


def _firestore_bool(val: bool) -> dict:
    return {"booleanValue": val}


def _firestore_null() -> dict:
    return {"nullValue": None}


def _firestore_timestamp(val: str) -> dict:
    return {"timestampValue": val}


def _list_all_users(headers: dict) -> list[dict]:
    """Fetch all user documents from Firestore."""
    url = f"{FIRESTORE_BASE_URL}/users"
    users = []
    page_token = None

    while True:
        params = {"pageSize": 100}
        if page_token:
            params["pageToken"] = page_token

        try:
            resp = requests.get(url, headers=headers, params=params, timeout=15)
            if resp.status_code >= 400:
                logger.error("list users failed: %s", resp.text)
                break
            data = resp.json()
        except requests.RequestException:
            logger.exception("list users network error")
            break

        for doc in data.get("documents", []):
            uid = doc["name"].split("/")[-1]
            parsed = _parse_firestore_doc(doc)
            parsed["uid"] = uid
            users.append(parsed)

        page_token = data.get("nextPageToken")
        if not page_token:
            break

    return users


def _list_all_invoices(headers: dict) -> list[dict]:
    """Fetch all invoices from Firestore."""
    url = f"{FIRESTORE_BASE_URL}/invoices"
    invoices = []
    page_token = None

    while True:
        params = {"pageSize": 100}
        if page_token:
            params["pageToken"] = page_token

        try:
            resp = requests.get(url, headers=headers, params=params, timeout=15)
            if resp.status_code >= 400:
                logger.error("list invoices failed: %s", resp.text)
                break
            data = resp.json()
        except requests.RequestException:
            logger.exception("list invoices network error")
            break

        for doc in data.get("documents", []):
            inv_id = doc["name"].split("/")[-1]
            parsed = _parse_firestore_doc(doc)
            parsed["invoice_id"] = inv_id
            invoices.append(parsed)

        page_token = data.get("nextPageToken")
        if not page_token:
            break

    return invoices


def _list_support_tickets(headers: dict) -> list[dict]:
    """Fetch all support tickets from Firestore."""
    url = f"{FIRESTORE_BASE_URL}/support_tickets"
    tickets = []
    page_token = None

    while True:
        params = {"pageSize": 100}
        if page_token:
            params["pageToken"] = page_token

        try:
            resp = requests.get(url, headers=headers, params=params, timeout=15)
            if resp.status_code >= 400:
                break
            data = resp.json()
        except requests.RequestException:
            break

        for doc in data.get("documents", []):
            tid = doc["name"].split("/")[-1]
            parsed = _parse_firestore_doc(doc)
            parsed["ticket_id"] = tid
            tickets.append(parsed)

        page_token = data.get("nextPageToken")
        if not page_token:
            break

    return tickets


def _get_user_devices(headers: dict, uid: str) -> list[dict]:
    """Fetch device docs for a user."""
    url = f"{FIRESTORE_BASE_URL}/devices/{uid}/active_devices"
    try:
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code >= 400:
            return []
        docs = resp.json().get("documents", [])
        return [_parse_firestore_doc(d) for d in docs]
    except requests.RequestException:
        return []


def _get_device_doc_ids(headers: dict, uid: str) -> list[str]:
    """Return full document paths for a user's devices."""
    url = f"{FIRESTORE_BASE_URL}/devices/{uid}/active_devices"
    try:
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code >= 400:
            return []
        docs = resp.json().get("documents", [])
        return [d["name"].split("/documents/")[-1] for d in docs]
    except requests.RequestException:
        return []


# ---------------------------------------------------------------------------
# Router factory
# ---------------------------------------------------------------------------

def create_admin_router(state, templates: Jinja2Templates) -> APIRouter:
    """Create and return the admin APIRouter."""

    router = APIRouter()

    # ===================================================================
    # Page routes
    # ===================================================================

    @router.get("/admin", response_class=HTMLResponse)
    async def admin_page(request: Request):
        _require_admin()
        return templates.TemplateResponse(request=request, name="admin/admin.html")

    @router.get("/admin/login", response_class=HTMLResponse)
    async def admin_login_page(request: Request):
        return templates.TemplateResponse(request=request, name="admin/admin.html")

    # ===================================================================
    # API — Users
    # ===================================================================

    @router.get("/admin/api/users")
    async def api_list_users():
        _require_admin()
        headers = _auth_headers(state)
        users = _list_all_users(headers)

        # Enrich with device count
        for user in users:
            uid = user.get("uid", "")
            devices = _get_user_devices(headers, uid)
            user["devices_count"] = len(devices)
            user["devices_max"] = 999 if user.get("role") in ("admin", "super_admin") else 2

        return {"users": users}

    @router.post("/admin/api/users")
    async def api_create_user(request: Request):
        _require_admin()
        body = await request.json()
        name = body.get("name", "").strip()
        email = body.get("email", "").strip()
        password = body.get("password", "").strip()
        role = body.get("role", "user")
        plan = body.get("plan", "free")

        if not name or not email or not password:
            return {"ok": False, "message": "Name, email, and password are required."}

        # Create Firebase Auth account
        try:
            resp = requests.post(
                AUTH_SIGN_UP_URL,
                json={"email": email, "password": password, "returnSecureToken": True},
                timeout=15,
            )
            data = resp.json()
            if "error" in data:
                code = data["error"].get("message", "UNKNOWN_ERROR")
                return {"ok": False, "message": f"Firebase error: {code}"}

            new_uid = data["localId"]
        except requests.RequestException as exc:
            return {"ok": False, "message": f"Network error: {exc}"}

        # Create Firestore profile using the NEW user's own token so that
        # Firestore rules (which allow create when auth.uid == uid) are
        # satisfied even before admin-write rules are deployed.
        now = datetime.now(timezone.utc).isoformat()
        new_user_token = data.get("idToken")
        if new_user_token:
            profile_headers = {
                "Authorization": f"Bearer {new_user_token}",
                "Content-Type": "application/json",
            }
        else:
            # Fallback to admin token (works once admin-write rules are deployed)
            profile_headers = _auth_headers(state)

        profile_body = {
            "fields": {
                "name": _firestore_string(name),
                "email": _firestore_string(email),
                "role": _firestore_string(role),
                "plan": _firestore_string(plan),
                "plan_status": _firestore_string("active"),
                "plan_expiry": _firestore_null(),
                "plan_price": _firestore_int(0),
                "selected_indices": {"arrayValue": {"values": []}},
                "license_key": _firestore_null(),
                "created_at": _firestore_timestamp(now),
                "downloaded_at": _firestore_null(),
                "last_login": _firestore_timestamp(now),
                "deleted": _firestore_bool(False),
                "deleted_at": _firestore_null(),
            }
        }

        url = f"{FIRESTORE_BASE_URL}/users?documentId={new_uid}"
        try:
            resp = requests.post(url, headers=profile_headers, json=profile_body, timeout=15)
            if resp.status_code >= 400:
                logger.error("create user profile failed: %s", resp.text)
                return {"ok": False, "message": "Auth account created but profile creation failed."}
        except requests.RequestException as exc:
            return {"ok": False, "message": f"Profile creation error: {exc}"}

        return {"ok": True, "message": "User created successfully.", "uid": new_uid}

    @router.post("/admin/api/users/{uid}/assign-plan")
    async def api_assign_plan(uid: str, request: Request):
        _require_admin()
        body = await request.json()
        plan = body.get("plan", "free")
        price = body.get("price", 0)
        payment_id = body.get("payment_id", "")

        headers = _auth_headers(state)
        now = datetime.now(timezone.utc).isoformat()

        # Compute expiry: 30 days from now for paid plans
        expiry = _firestore_null()
        if plan != "free":
            exp_dt = datetime.now(timezone.utc) + timedelta(days=30)
            expiry = _firestore_timestamp(exp_dt.isoformat())

        # Fetch user email for the invoice (before updating)
        user_email = ""
        try:
            user_resp = requests.get(
                f"{FIRESTORE_BASE_URL}/users/{uid}", headers=headers, timeout=15
            )
            if user_resp.status_code < 400:
                user_doc = _parse_firestore_doc(user_resp.json())
                user_email = user_doc.get("email", "")
        except requests.RequestException:
            pass

        # Update user document
        url = (
            f"{FIRESTORE_BASE_URL}/users/{uid}"
            "?updateMask.fieldPaths=plan"
            "&updateMask.fieldPaths=plan_status"
            "&updateMask.fieldPaths=plan_price"
            "&updateMask.fieldPaths=plan_expiry"
        )
        patch_body = {
            "fields": {
                "plan": _firestore_string(plan),
                "plan_status": _firestore_string("active"),
                "plan_price": _firestore_int(int(price)),
                "plan_expiry": expiry,
            }
        }
        user_updated = False
        try:
            resp = requests.patch(url, headers=headers, json=patch_body, timeout=15)
            if resp.status_code < 400:
                user_updated = True
            else:
                logger.error("assign-plan user update failed: %s", resp.text)
        except requests.RequestException as exc:
            logger.error("assign-plan user update error: %s", exc)

        # Create invoice (admin can always write to invoices collection)
        inv_id = f"BSA-INV-{uuid.uuid4().hex[:6].upper()}"
        inv_body = {
            "fields": {
                "invoice_id": _firestore_string(inv_id),
                "uid": _firestore_string(uid),
                "user_email": _firestore_string(user_email),
                "plan": _firestore_string(plan),
                "amount": _firestore_int(int(price)),
                "payment_id": _firestore_string(payment_id),
                "created_at": _firestore_timestamp(now),
            }
        }
        inv_url = f"{FIRESTORE_BASE_URL}/invoices?documentId={inv_id}"
        try:
            requests.post(inv_url, headers=headers, json=inv_body, timeout=15)
        except requests.RequestException:
            logger.exception("invoice creation failed")

        if user_updated:
            return {"ok": True, "message": f"Plan '{plan}' assigned. Invoice {inv_id} created."}
        else:
            return {
                "ok": True,
                "message": f"Invoice {inv_id} created but user profile update failed "
                           f"(deploy updated Firestore rules to enable admin writes to user docs).",
            }

    @router.post("/admin/api/users/{uid}/revoke")
    async def api_revoke_plan(uid: str):
        _require_admin()
        headers = _auth_headers(state)

        url = (
            f"{FIRESTORE_BASE_URL}/users/{uid}"
            "?updateMask.fieldPaths=plan_status"
        )
        patch_body = {
            "fields": {
                "plan_status": _firestore_string("revoked"),
            }
        }
        try:
            resp = requests.patch(url, headers=headers, json=patch_body, timeout=15)
            if resp.status_code == 403:
                return {"ok": False, "message": "Permission denied. Deploy updated Firestore rules to allow admin writes to user docs."}
            if resp.status_code >= 400:
                return {"ok": False, "message": f"Failed: {resp.text}"}
        except requests.RequestException as exc:
            return {"ok": False, "message": f"Network error: {exc}"}

        return {"ok": True, "message": "Plan revoked."}

    @router.post("/admin/api/users/{uid}/reset-password")
    async def api_reset_password(uid: str):
        _require_admin()
        headers = _auth_headers(state)

        # Look up the user's email from Firestore
        try:
            resp = requests.get(
                f"{FIRESTORE_BASE_URL}/users/{uid}", headers=headers, timeout=15
            )
            if resp.status_code >= 400:
                return {"ok": False, "message": "Could not find user."}
            user_doc = _parse_firestore_doc(resp.json())
            email = user_doc.get("email", "")
            if not email:
                return {"ok": False, "message": "User has no email on file."}
        except requests.RequestException as exc:
            return {"ok": False, "message": f"Network error: {exc}"}

        # Send password reset email via Firebase Auth REST API
        reset_url = f"https://identitytoolkit.googleapis.com/v1/accounts:sendOobCode?key={FIREBASE_API_KEY}"
        try:
            resp = requests.post(
                reset_url,
                json={"requestType": "PASSWORD_RESET", "email": email},
                timeout=15,
            )
            data = resp.json()
            if "error" in data:
                code = data["error"].get("message", "UNKNOWN_ERROR")
                return {"ok": False, "message": f"Firebase error: {code}"}
        except requests.RequestException as exc:
            return {"ok": False, "message": f"Network error: {exc}"}

        return {"ok": True, "message": f"Password reset email sent to {email}."}

    @router.post("/admin/api/users/{uid}/reset-devices")
    async def api_reset_devices(uid: str):
        _require_admin()
        headers = _auth_headers(state)

        doc_paths = _get_device_doc_ids(headers, uid)
        deleted = 0
        for path in doc_paths:
            try:
                url = f"{FIRESTORE_BASE_URL}/{path}"
                resp = requests.delete(url, headers=headers, timeout=15)
                if resp.status_code < 400:
                    deleted += 1
            except requests.RequestException:
                pass

        return {"ok": True, "message": f"Deleted {deleted} device(s)."}

    @router.delete("/admin/api/users/{uid}")
    async def api_delete_user(uid: str):
        _require_admin()
        headers = _auth_headers(state)
        now = datetime.now(timezone.utc).isoformat()

        url = (
            f"{FIRESTORE_BASE_URL}/users/{uid}"
            "?updateMask.fieldPaths=deleted"
            "&updateMask.fieldPaths=deleted_at"
        )
        patch_body = {
            "fields": {
                "deleted": _firestore_bool(True),
                "deleted_at": _firestore_timestamp(now),
            }
        }
        try:
            resp = requests.patch(url, headers=headers, json=patch_body, timeout=15)
            if resp.status_code == 403:
                return {"ok": False, "message": "Permission denied. Deploy updated Firestore rules to allow admin writes to user docs."}
            if resp.status_code >= 400:
                return {"ok": False, "message": f"Failed: {resp.text}"}
        except requests.RequestException as exc:
            return {"ok": False, "message": f"Network error: {exc}"}

        return {"ok": True, "message": "User soft-deleted."}

    @router.get("/admin/api/users/export-csv")
    async def api_export_users_csv():
        _require_admin()
        headers = _auth_headers(state)
        users = _list_all_users(headers)

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["UID", "Name", "Email", "Role", "Plan", "Plan Status", "Created At", "Downloaded At"])
        for u in users:
            writer.writerow([
                u.get("uid", ""),
                u.get("name", ""),
                u.get("email", ""),
                u.get("role", ""),
                u.get("plan", ""),
                u.get("plan_status", ""),
                u.get("created_at", ""),
                u.get("downloaded_at", ""),
            ])

        output.seek(0)
        return StreamingResponse(
            io.BytesIO(output.getvalue().encode("utf-8")),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=users_export.csv"},
        )

    # ===================================================================
    # API — Analytics
    # ===================================================================

    @router.get("/admin/api/analytics")
    async def api_analytics():
        _require_admin()
        headers = _auth_headers(state)
        users = _list_all_users(headers)
        now = datetime.now(timezone.utc)

        total = len(users)
        active_subs = sum(
            1 for u in users
            if u.get("plan", "free") != "free"
            and u.get("plan_status") == "active"
            and not u.get("deleted", False)
        )

        # Signups in last 7 and 30 days
        signups_7d = 0
        signups_30d = 0
        plan_counts = {}

        for u in users:
            if u.get("deleted", False):
                continue

            created = u.get("created_at")
            if created:
                try:
                    dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
                    if (now - dt).days <= 7:
                        signups_7d += 1
                    if (now - dt).days <= 30:
                        signups_30d += 1
                except (ValueError, TypeError):
                    pass

            plan = u.get("plan", "free")
            if u.get("plan_status") == "active" and plan != "free":
                plan_counts[plan] = plan_counts.get(plan, 0) + 1

        return {
            "total_users": total,
            "active_subs": active_subs,
            "signups_7d": signups_7d,
            "signups_30d": signups_30d,
            "plan_breakdown": plan_counts,
        }

    # ===================================================================
    # API — Invoices
    # ===================================================================

    @router.get("/admin/api/invoices")
    async def api_invoices():
        _require_admin()
        headers = _auth_headers(state)
        invoices = _list_all_invoices(headers)

        # Enrich invoices with user name/email for display
        users = _list_all_users(headers)
        user_map = {u.get("uid", ""): u for u in users}
        for inv in invoices:
            uid = inv.get("uid", "")
            user = user_map.get(uid, {})
            inv["user_name"] = user.get("name", "")
            inv["user_email"] = user.get("email", uid)

        return {"invoices": invoices}

    # ===================================================================
    # API — Earnings
    # ===================================================================

    @router.get("/admin/api/earnings")
    async def api_earnings():
        _require_admin()
        headers = _auth_headers(state)
        invoices = _list_all_invoices(headers)
        now = datetime.now(timezone.utc)

        today = 0
        week = 0
        month = 0
        six_months = 0
        one_year = 0
        all_time = 0

        transactions = []

        for inv in invoices:
            amount = inv.get("amount", 0) or 0
            created = inv.get("created_at")
            all_time += amount

            transactions.append({
                "invoice_id": inv.get("invoice_id", ""),
                "plan": inv.get("plan", ""),
                "amount": amount,
                "payment_id": inv.get("payment_id", ""),
                "created_at": created,
            })

            if created:
                try:
                    dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
                    delta = (now - dt).days
                    if delta <= 0:
                        today += amount
                    if delta <= 7:
                        week += amount
                    if delta <= 30:
                        month += amount
                    if delta <= 180:
                        six_months += amount
                    if delta <= 365:
                        one_year += amount
                except (ValueError, TypeError):
                    pass

        return {
            "today": today,
            "week": week,
            "month": month,
            "six_months": six_months,
            "one_year": one_year,
            "all_time": all_time,
            "transactions": transactions,
        }

    # ===================================================================
    # API — Support tickets
    # ===================================================================

    @router.get("/admin/api/support-tickets")
    async def api_support_tickets():
        _require_admin()
        headers = _auth_headers(state)
        tickets = _list_support_tickets(headers)
        return {"tickets": tickets}

    @router.post("/admin/api/support-tickets/{ticket_id}/resolve")
    async def api_resolve_ticket(ticket_id: str):
        _require_admin()
        headers = _auth_headers(state)
        now = datetime.now(timezone.utc).isoformat()

        url = (
            f"{FIRESTORE_BASE_URL}/support_tickets/{ticket_id}"
            "?updateMask.fieldPaths=status"
            "&updateMask.fieldPaths=resolved_at"
        )
        patch_body = {
            "fields": {
                "status": _firestore_string("resolved"),
                "resolved_at": _firestore_timestamp(now),
            }
        }
        try:
            resp = requests.patch(url, headers=headers, json=patch_body, timeout=15)
            if resp.status_code >= 400:
                return {"ok": False, "message": f"Failed: {resp.text}"}
        except requests.RequestException as exc:
            return {"ok": False, "message": f"Network error: {exc}"}

        return {"ok": True, "message": "Ticket resolved."}

    # ===================================================================
    # API — Releases
    # ===================================================================

    @router.get("/admin/api/release")
    async def api_get_release():
        _require_admin()
        headers = _auth_headers(state)

        url = f"{FIRESTORE_BASE_URL}/app_config/release"
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            if resp.status_code >= 400:
                return {"version": "1.0.0", "download_url": ""}
            doc = _parse_firestore_doc(resp.json())
            # Support both field names: current_version (original) and version
            version = doc.get("current_version") or doc.get("version", "1.0.0")
            return {
                "version": version,
                "download_url": doc.get("download_url", ""),
            }
        except requests.RequestException:
            return {"version": "1.0.0", "download_url": ""}

    @router.post("/admin/api/release")
    async def api_update_release(request: Request):
        _require_admin()
        body = await request.json()
        version = body.get("version", "").strip()
        download_url = body.get("download_url", "").strip()

        if not version:
            return {"ok": False, "message": "Version is required."}

        headers = _auth_headers(state)
        url = f"{FIRESTORE_BASE_URL}/app_config/release"
        doc_body = {
            "fields": {
                "current_version": _firestore_string(version),
                "download_url": _firestore_string(download_url),
                "updated_at": _firestore_timestamp(
                    datetime.now(timezone.utc).isoformat()
                ),
            }
        }
        try:
            # Use PATCH to create or update
            resp = requests.patch(url, headers=headers, json=doc_body, timeout=15)
            if resp.status_code >= 400:
                return {"ok": False, "message": f"Failed: {resp.text}"}
        except requests.RequestException as exc:
            return {"ok": False, "message": f"Network error: {exc}"}

        return {"ok": True, "message": f"Version updated to {version}."}

    return router
