# BS Algo Trader — Licensing, Admin Dashboard & Production Readiness

**Date:** 2026-04-03
**Status:** Approved
**Revision:** 3 (final — all review issues resolved)

---

## 1. Overview

Transform BS Algo Trader from a development project into a distributable product with:
- Subscription-based licensing (Firebase backend)
- Admin dashboard for managing users, plans, invoices, and releases
- Self-signup for free users (viral distribution)
- Razorpay payment integration for paid plans
- Production cleanup and PyInstaller packaging

## 2. Distribution Model

The .exe can be freely shared. Anyone can create a free account and paper trade. Live trading requires a paid plan (self-purchase via Razorpay or admin-assigned).

### Plan Tiers

| Tier | Price | Indices | Live Trading | Device Limit |
|------|-------|---------|-------------|-------------|
| Free | 0 | All (paper only) | No | 2 |
| Basic | TBD | 1 index (user chooses) | Yes | 2 |
| Essential | TBD | 2 indices (user chooses) | Yes | 2 |
| Pro | TBD | 3 indices + premium support | Yes | 2 |
| Ultimate | TBD | All indices + premium support | Yes | 2 |

**Index selection:** Basic/Essential/Pro users choose their indices from Settings. Nifty 50 is the default first index. Index changes require the bot to be stopped and all positions on deselected indices to be closed first. The Settings UI greys out index deselection if open positions exist on that index.

**Plan downgrade:** If a user downgrades (expiry or admin action), it takes effect on next app startup. The app keeps only the first N indices (by order added) and disables the rest with a notification. If the user had open positions from a previous session on now-restricted indices, those positions show in read-only view for historical reference but no new trades are allowed on those indices.

### Role Hierarchy

| Role | Device Limit | Plan Restriction | Admin Access |
|------|-------------|-----------------|-------------|
| super_admin | None | None | Full |
| admin | None | None | Full |
| user | 2 devices | Based on plan | None (admin routes return 404) |

### .exe Distribution

The .exe binary is hosted on **Google Drive** (simplest for small user base, shareable link). The download URL is stored in `app_config/release` in Firestore. Can migrate to Firebase Storage or GitHub Releases later if needed.

## 3. Firebase Backend

### 3.1 Authentication

**Use Firebase Authentication** (not custom auth). Firebase Auth handles:
- Email/password registration and login
- Password hashing (bcrypt/scrypt internally)
- Brute-force and rate-limit protection
- Email verification and password reset flows
- Session management via Firebase ID tokens (JWT)

The app uses Firebase ID tokens for all API calls. No custom session token system needed.

**Token flow:**
1. User logs in → Firebase Auth REST API returns ID token (JWT, 1-hour expiry) + refresh token
2. App stores refresh token locally (encrypted with machine-key Fernet encryption, same mechanism as `account_manager.py`)
3. On each API call, app sends ID token in `Authorization: Bearer <token>` header
4. Cloud Functions verify token via `firebase_admin.auth.verify_id_token()`
5. Token auto-refreshes via Firebase Auth REST API using refresh token (no user interaction needed)

**Important:** The .exe does NOT bundle `firebase-admin` SDK (heavy, includes grpcio). Instead, `license_client.py` uses the `requests` library to call:
- Firebase Auth REST API (`https://identitytoolkit.googleapis.com/v1/...`) for login/register/token refresh
- Firebase Cloud Functions HTTP endpoints for all other operations

The `firebase-admin` SDK is only used **server-side** in Cloud Functions.

### 3.2 Firestore Schema

**`users/{uid}`** (uid = Firebase Auth UID)
```
name: string
email: string
role: "super_admin" | "admin" | "user"
plan: "ultimate" | "pro" | "essential" | "basic" | "free" | null
plan_status: "active" | "expired" | "revoked" | null
plan_expiry: timestamp | null
plan_price: number
selected_indices: string[] (user's chosen indices for their plan)
license_key: string | null (auto-generated for paid plans)
created_at: timestamp
downloaded_at: timestamp | null (set on first activate_device() call)
last_login: timestamp
deleted: boolean (default false — for soft delete)
deleted_at: timestamp | null
```

**`selected_indices` vs local `indices.json`:** The server `selected_indices` is the source of truth for WHICH indices the user is entitled to. The local `config/indices.json` holds per-index settings (lot size, timeframe, etc.). `license_gate.get_allowed_indices()` filters based on the server value. When the user changes indices in Settings, the app calls `update_selected_indices()` Cloud Function, then locally enables/disables accordingly.

**`devices/{uid}/active_devices/{device_id}`**
```
fingerprint: string (SHA256 of hardware IDs)
device_name: string (hostname)
activated_at: timestamp
last_seen: timestamp
```

**`invoices/{invoice_id}`**
```
invoice_number: string (BSA-INV-000001 format)
user_id: string
user_name: string
plan: string
amount: number
payment_id: string ("admin_assigned" | "razorpay_<id>")
created_at: timestamp
```

**Invoice auto-increment:** Use a Firestore counter document (`counters/invoices → {next: 1}`) with a transaction to atomically increment and read. This prevents duplicate invoice numbers under concurrent writes.

**`plans/{plan_id}`**
```
name: string
price: number
max_indices: number (1, 2, 3, or -1 for unlimited)
default_indices: string[] (pre-selected indices for this plan)
live_trading: boolean
duration_days: number (30 for monthly)
priority_support: boolean
sort_order: number
```

**`support_tickets/{ticket_id}`**
```
user_id: string
user_name: string
user_email: string
message: string
screenshot_url: string | null (stored in Firebase Storage, free tier: 5GB)
status: "open" | "resolved"
admin_response: string | null
created_at: timestamp
resolved_at: timestamp | null
```

**`app_config/release`**
```
current_version: string (e.g., "1.0.0")
last_built: timestamp
download_url: string (Google Drive link to .exe)
```

**`admin_audit_log/{log_id}`**
```
admin_uid: string
admin_name: string
action: string (e.g., "assign_plan", "delete_user", "reset_password", "reset_devices")
target_uid: string
details: string (e.g., "Changed plan from free to pro")
created_at: timestamp
```

**`counters/invoices`**
```
next: number (auto-incremented via transaction)
```

### 3.3 Required Firestore Indexes

```
users: (role ASC, created_at DESC) — for admin user listing
users: (plan_status ASC, plan ASC) — for analytics by plan
invoices: (created_at DESC) — for invoice listing
support_tickets: (status ASC, created_at DESC) — for support tab
admin_audit_log: (created_at DESC) — for audit trail
```

**Note on admin queries:** Firestore does not support full-text search or SQL LIKE queries. For admin user search (100-500 users), the `admin_list_users` Cloud Function fetches all non-deleted users and filters in-memory in Python, then applies pagination post-filter. This is efficient at this scale. For earnings aggregation, the Cloud Function fetches invoices in the date range and sums amounts in Python (no Firestore SUM available).

### 3.4 Cloud Functions (Python 2nd Gen)

**Note on cold starts:** Python Cloud Functions have 3-5 second cold starts. For `validate_license()` (called on every app startup), this is acceptable — the app shows a splash/loading screen. If cold starts become problematic at scale, set minimum instance count to 1 (moves off free tier for that function).

**User Management (uses Firebase Auth):**
- `register(name, email, password)` — creates Firebase Auth user + Firestore profile with free plan
- `activate_with_key(email, license_key)` — looks up key in Firestore, creates a custom token for that user, returns ID token. This is for users who received a key via admin/email — the key acts as an activation code, not a password substitute. After first activation, user logs in with email + password.
- `admin_reset_password(admin_token, uid)` — generates temp password server-side via Firebase Auth, emails it to user. Admin never sees the password.

**License Validation:**
- `validate_license(id_token, device_fingerprint)` — verifies Firebase ID token, returns plan details
  - Checks: account exists, not soft-deleted, plan not expired/revoked, device registered
  - Also returns: `current_app_version` (for update check in app)
  - Returns: `{valid, plan, plan_status, expiry, indices_allowed, live_trading, role, app_version}`

**Device Management:**
- `activate_device(id_token, device_fingerprint, device_name)` — registers device
  - **Deduplication:** If a device with the same fingerprint already exists for this user, updates `last_seen` instead of creating a new entry (handles reinstall scenario)
  - Users: max 2 unique devices, rejects if full
  - Admins: unlimited devices
  - Sets `downloaded_at` on user if null (first activation)
  - Returns: `{ok, devices_used, devices_max}`
- `deactivate_device(id_token, device_id)` — frees a device slot

**Note on device fingerprint instability:** Hardware changes (new disk, BIOS update) may change the fingerprint, causing the user to consume a new device slot. Recovery path: admin clicks "Reset Devices" in admin panel, which clears all slots. Users can also deactivate a device from Settings to free a slot.

**User Self-Service:**
- `update_selected_indices(id_token, indices[])` — validates count against plan's `max_indices`, validates indices are valid symbols, updates `selected_indices` on user document
- `submit_support_ticket(id_token, message, screenshot_url)` — creates a support ticket in Firestore. Screenshot is uploaded to Firebase Storage by the client first, URL is passed here.
- `get_plans()` — public, returns all plans with pricing (for upgrade UI)

**Payment (Razorpay):**
- `create_order(id_token, plan_id)` — creates Razorpay order, returns order_id + amount + razorpay_key_id
- `payment_webhook(razorpay_payload)` — triggered on successful payment
  - Verifies Razorpay signature (HMAC-SHA256 with webhook secret)
  - Activates plan on user account (sets plan, plan_status, plan_expiry)
  - Generates license key (if first paid plan)
  - Creates invoice record (with atomic counter for invoice number)
  - Sends confirmation email (via mail collection trigger)
- **Failed/disputed payments** are handled via the Razorpay merchant dashboard. The webhook only fires on successful payment confirmation. No local handling of failed payments is needed.

**Payment verification in the app:** After Razorpay checkout closes, the app polls `validate_license()` every 3 seconds for up to 30 seconds, showing a "Verifying payment..." spinner. If the webhook is slow, show "Payment received, plan will activate shortly — it will be active on next startup."

**Plan Renewal:**
- Same Razorpay flow as initial purchase — user clicks "Renew", pays, webhook extends `plan_expiry`
- Same license key is retained, expiry date extended
- Cloud Function sends renewal confirmation email
- **Pre-expiry reminders:** A scheduled Cloud Function (`check_expiry_reminders`) runs daily at 9 AM IST, sends email 7 days and 1 day before expiry
- **Mid-trading-day expiry/revocation:** Plan expiry AND admin revocation are both checked at app startup only, not mid-session. If a plan expires or is revoked while the user is running the app, they finish the day normally. Next startup triggers read-only mode. This is critical for a trading app — never yank access while positions are open.

**Admin APIs (role-gated — verify ID token + check role in Firestore, all actions logged to audit trail):**
- `admin_list_users(id_token, search, limit)` — fetches all non-deleted users, filters in-memory by search term, returns paginated results
- `admin_create_user(id_token, name, email, role, plan)` — creates Firebase Auth user + Firestore profile + generates key + sends welcome email
- `admin_update_user(id_token, uid, fields)` — update role, plan, etc. + logs to audit trail
- `admin_delete_user(id_token, uid)` — soft delete (sets deleted=true, deleted_at) + disables Firebase Auth account + logs audit
- `admin_assign_plan(id_token, uid, plan_id)` — assigns plan + creates invoice + logs audit
- `admin_revoke_plan(id_token, uid)` — revokes subscription + logs audit
- `admin_reset_password(id_token, uid)` — generates temp password server-side + sends email + logs audit
- `admin_reset_devices(id_token, uid)` — clears all device registrations + logs audit
- `admin_export_users_csv(id_token)` — returns CSV of all users
- `admin_get_analytics(id_token)` — stats for analytics tab (computed in-memory from user docs)
- `admin_list_invoices(id_token, limit, last_doc_id)` — cursor-based pagination using last document ID
- `admin_get_earnings(id_token, date_from, date_to)` — fetches invoices in range, sums amounts in Python
- `admin_list_support_tickets(id_token)` — open/resolved tickets
- `admin_resolve_ticket(id_token, ticket_id, response)` — marks resolved, emails user with admin response
- `admin_delete_ticket(id_token, ticket_id)` — deletes ticket
- `admin_update_release(id_token, version, notify)` — updates version, optionally emails all active users

### 3.5 Firestore Security Rules

```
- users/{uid}: read by self (uid match) or admin role, write only via Cloud Functions
- devices/{uid}/*: read/write by self or admin
- invoices/*: read only by admin role, write via Cloud Functions
- plans/*: read by anyone (public pricing), write by admin
- support_tickets/*: create by authenticated user (own uid), read/update/delete by admin
- app_config/*: read by anyone, write by admin
- admin_audit_log/*: read by admin, write only via Cloud Functions
- counters/*: read/write only via Cloud Functions
- mail/*: write by Cloud Functions only (trigger email extension reads these)
```

### 3.6 Email

Firebase Auth handles: password reset emails, email verification (built-in customizable templates).

For custom emails (welcome, plan activation, renewal reminder, update notification, support ticket response):
Use **Firebase Extension "Trigger Email from Firestore"** with **Gmail SMTP** (free, up to 500 emails/day) or **SendGrid free tier** (100 emails/day). The extension watches a `mail/` collection — write a doc and it sends automatically.

```
mail/{auto_id}
  to: "user@gmail.com"
  template:
    name: "welcome" | "plan_activated" | "expiry_reminder" | "update_available" | "support_response"
    data: {name, plan, expiry, version, response, ...}
```

### 3.7 Firebase Storage

Used for support ticket screenshots only. Free tier: 5GB storage, 1GB/day downloads. More than sufficient.

Upload flow: Client uploads screenshot via Firebase Storage REST API → gets download URL → passes URL to `submit_support_ticket()`.

### 3.8 Firebase Free Tier Budget (100-500 users)

| Resource | Free Tier Limit | Estimated Daily Usage (500 users) | Status |
|----------|----------------|----------------------------------|--------|
| Firestore reads | 50,000/day | ~2,000 (500 startups + admin) | OK |
| Firestore writes | 20,000/day | ~600 (signals, sessions) | OK |
| Cloud Functions | 2M invocations/month | ~20,000/month | OK |
| Firebase Auth | 50,000 MAU | 500 | OK |
| Storage | 5GB | Minimal (screenshots) | OK |
| Hosting | 10GB/month | N/A (not used) | OK |

**Scale path:** At 500+ active users with heavy admin usage, upgrade to Blaze (pay-as-you-go). Costs remain very low (<$5/month) until thousands of users.

## 4. App-side Licensing

### 4.1 New Files

```
bs_algo/
├── licensing/
│   ├── __init__.py
│   ├── license_client.py      # HTTP calls (requests library) to Cloud Functions + Firebase Auth REST API
│   ├── device_fingerprint.py  # Hardware ID generation (Windows WMI)
│   ├── license_gate.py        # Enforces plan restrictions app-wide (singleton, checked by signal_manager + app.py)
│   ├── license_cache.py       # Machine-key Fernet encrypted local cache for offline grace
│   └── firebase_config.py     # Firebase project URL + API key (public config, no secrets)
```

**Dependencies added to .exe:** Only `requests` (already lightweight). No `firebase-admin`, no `grpcio`. All Firebase interaction is via REST APIs and Cloud Function HTTP endpoints.

Note: `firebase_config.py` contains only the Firebase project URL and web API key (same as what's in any Firebase web app — this is public info). Server-side authorization via Firebase ID tokens is the real security boundary. Client-side checks are advisory only (for UX), server enforces everything.

### 4.2 Startup Flow

```
App launches
├── Saved credentials? (encrypted local file with refresh token)
│   ├── NO → Show activation screen
│   │         ├── [Create Account] → name + email + password → register() → free plan → auto-login
│   │         ├── [Login] → email + password → Firebase Auth REST API → whatever plan they have
│   │         └── [Activate with Key] → email + license key → activate_with_key() → logs in with plan
│   │         └── Footer: "Can't access your account? Email support@bsalgo.com"
│   └── YES → Refresh ID token via Firebase Auth REST API (refresh token endpoint)
│             ├── SUCCESS → Call validate_license()
│             │             ├── VALID → Start app with plan restrictions
│             │             ├── EXPIRED → Read-only mode (banner: "Subscription expired — Renew")
│             │             └── REVOKED/DELETED → Clear local cache, show activation screen
│             └── TOKEN REFRESH FAILED (network error) → Check cached license
│                                                        ├── Last validated < 3 days → Normal operation
│                                                        └── Last validated >= 3 days → Read-only mode
```

**Logout flow:** User clicks Logout in Settings → clear local refresh token + license cache → show activation screen. Device registration stays active (they're still on that device, just logged out).

**Multiple instances:** `main.py` already uses `find_free_port()` — a second instance gets a different port. Both share the same device fingerprint and login. This is fine from a licensing perspective. Consider adding a simple lock file check in a future version to prevent confusion.

### 4.3 Plan Enforcement

**In `signal_manager.py`:**
```python
allowed_indices = license_gate.get_allowed_indices()
if symbol not in allowed_indices:
    continue  # skip signal generation for this index

if not license_gate.is_live_trading_allowed():
    # Force paper mode, hide live/paper toggle in UI
```

**In `app.py` (web routes):**
```python
# Read-only mode: disable these endpoints
if license_gate.is_read_only():
    # /api/engine/start → 403 "Subscription expired"
    # /api/engine/resume → 403
    # /api/mode/live → 403
    # All GET endpoints still work (history, settings, performance)
```

**In dashboard UI:**
```
# Show plan badge in sidebar: "FREE" / "BASIC" / "PRO" etc.
# Free plan: hide live/paper toggle entirely (paper only)
# Show expiry warning 7 days before: "Plan expires in X days — Renew"
# Expired: persistent banner at top, trading controls disabled, "Renew" button
# Upgrade button in sidebar for free/lower plans → opens plan selection with Razorpay
# Version check: if server returns newer app_version, show "Update available — Download" banner
```

### 4.4 Device Fingerprint

```python
# device_fingerprint.py
import hashlib, subprocess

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
        import platform
        parts.append(platform.node())
    raw = "|".join(p or "" for p in parts)
    return hashlib.sha256(raw.encode()).hexdigest()

def _wmi_query(wmi_class: str, field: str) -> str:
    """Query Windows WMI for a hardware identifier."""
    try:
        result = subprocess.check_output(
            f'wmic path {wmi_class} get {field}',
            shell=True, text=True, timeout=5
        )
        lines = [l.strip() for l in result.strip().split('\n') if l.strip() and l.strip() != field]
        return lines[0] if lines else ""
    except Exception:
        return ""
```

### 4.5 License Cache (Offline Grace)

```python
# license_cache.py
# Stores last validation result using machine-key Fernet encryption
# (same _get_machine_key() mechanism as account_manager.py — PBKDF2 with hostname + machine + user salt)
#
# Fields cached: email, plan, plan_status, expiry, indices_allowed, live_trading, role, validated_at
# Location: data/license_cache.enc (next to the SQLite DBs)
#
# On startup: if server unreachable, load cache
# Grace period: 3 days from validated_at timestamp
# Cache is invalidated (deleted) on: logout, account deletion response, manual clear
#
# Offline grace + live trading: If internet is down but cached license is valid,
# the user can still trade via AngelOne (AngelOne connectivity is separate from Firebase).
# This is intentional — license validation is not required per-trade.
```

## 5. Admin Dashboard

### 5.1 Access Control

- Lives at `/admin` in the same FastAPI app
- Middleware returns **404** (not 403) for non-admin users — admin panel is invisible to regular users
- Admin login at `/admin/login` — only accessible if you know the URL
- Uses Firebase ID token verified server-side; role checked in Firestore
- **Note:** Admin UI HTML/JS ships in the .exe (extractable via decompilation), but all admin APIs verify role server-side via Cloud Functions. The UI obscurity is a first layer; server-side auth is the real security boundary.

### 5.2 API Call Path

Admin dashboard JS calls **local FastAPI endpoints** (e.g., `/admin/api/users`), which proxy to Cloud Functions. This keeps Firebase Cloud Function URLs out of client-side JS and is consistent with the existing architecture where all API calls go through FastAPI.

```
Browser → localhost:5000/admin/api/users → FastAPI admin_api.py → Cloud Function admin_list_users → Firestore
```

### 5.3 Tabs

**Tab 1: Users**
- Search bar (name/email), "+ Create User" button, "Export CSV" button
- Table columns: Avatar+Name | Email | Role (dropdown: user/admin) | Subscription (status badge + plan + price) | Revoke button | Downloaded (date) | Devices (x/2 + Reset button) | Action (Assign Plan dropdown + Delete icon)
- Create User modal: Name, Email, Role, Plan → auto-generates license key → sends welcome email
- Password reset: click → server generates temp password → sends email to user (admin never sees password)

**Tab 2: Analytics**
- Stat cards: Total Users | Active Subs | Total Signals | Signups (7d) | Signups (30d)
- Subscriptions by Plan breakdown table

**Tab 3: Support**
- Ticket list: User name | Email | Message | Date | Screenshot (view link) | Resolve button | Delete button
- Badge showing open ticket count in tab header
- Resolve action: admin types a response → saved to ticket + emailed to user

**Tab 4: Invoices**
- Table: Invoice # (BSA-INV-000XXX) | User | Plan | Amount | Payment ID | Date
- Auto-created on every plan assignment (admin) or Razorpay payment

**Tab 5: Earnings**
- Revenue cards: Today | This Week | This Month | 6 Months | 1 Year | All Time
- Transaction statement table + "Download CSV" button
- Filters: date range

**Tab 6: Releases**
- Current .exe version (editable input)
- Last built timestamp
- Download URL (editable — Google Drive link)
- "Publish & Notify All Users" button → updates version in Firestore + sends email to all active users
- "Save Without Notifying" button

### 5.4 New Files

```
bs_algo/web/
├── admin/
│   ├── __init__.py
│   ├── admin_routes.py      # Page routes (/admin, /admin/login)
│   ├── admin_api.py          # API routes (/admin/api/*) — proxies to Cloud Functions
│   └── admin_middleware.py   # Firebase ID token + role check, 404 for non-admins
├── templates/
│   ├── admin/
│   │   ├── admin.html        # Main admin panel (all 6 tabs, single page)
│   │   └── admin_login.html  # Admin login page
│   └── activation.html       # User activation/login/signup screen
```

## 6. Razorpay Integration

### 6.1 Flow

```
User clicks "Upgrade" in app sidebar
→ App shows plan selection page (prices fetched from Firestore plans collection via get_plans())
→ User selects plan → App calls create_order(id_token, plan_id) via local FastAPI proxy
→ Cloud Function creates Razorpay order → returns order_id + amount + razorpay_key_id
→ App page loads Razorpay JS checkout widget with the order details
→ User completes payment in Razorpay widget
→ Razorpay sends webhook to payment_webhook() Cloud Function
→ Cloud Function:
   1. Verifies Razorpay signature (HMAC-SHA256 with webhook secret)
   2. Activates plan on user (sets plan, plan_status, plan_expiry)
   3. Generates license key (if first paid plan)
   4. Creates invoice record (atomic counter for invoice number)
   5. Sends confirmation email (via mail collection trigger)
→ App polls validate_license() every 3 seconds for up to 30 seconds
   → Shows "Verifying payment..." spinner
   → On success: "Plan activated!" → refreshes dashboard with new plan
   → On timeout: "Payment received — plan will activate on next startup"
```

### 6.2 Failed/Disputed Payments

- The `payment_webhook` only fires on confirmed successful payments
- If user's bank debits but Razorpay marks it failed → handle refund via Razorpay merchant dashboard
- If user closes browser mid-payment → Razorpay handles gracefully (no charge)
- No local handling of failed payments is needed in the app

### 6.3 Razorpay Config

```
Firebase secrets (stored in Google Cloud Secret Manager, not in code, not in .exe):
  RAZORPAY_KEY_ID: "rzp_live_..."
  RAZORPAY_KEY_SECRET: "..."
  RAZORPAY_WEBHOOK_SECRET: "..."
```

Only `RAZORPAY_KEY_ID` is sent to the client (needed for checkout JS widget). Secrets stay server-side.

## 7. Production Cleanup

### 7.1 Code Changes
- Add `__version__ = "1.0.0"` in `bs_algo/__init__.py`
- Gate debug endpoints (`/api/debug/*`, `/api/demo/*`) behind `settings.json → debug_mode: false` (default false)
- Pin all dependency versions in `requirements.txt`
- Remove `demo_signals.csv` from repo
- Add `requests` to dependencies (for Firebase REST API calls)
- Do NOT add `firebase-admin` to .exe dependencies (server-side only)

### 7.2 Packaging
- Create `pyproject.toml` with project metadata
- Create `BS_Algo.spec` for PyInstaller (icon, version info, one-folder build)
- Remove `*.spec` from `.gitignore` (need to track `BS_Algo.spec` in version control)
- Include `config/`, `templates/`, `static/` in PyInstaller bundle
- Test PyInstaller build early — especially verify `requests` + `cryptography` bundle correctly
- First-run creates `data/` directory automatically (already does this)

## 8. Firebase Project Structure

```
firebase/
├── functions/
│   ├── main.py               # All Cloud Functions
│   ├── requirements.txt      # firebase-admin, razorpay, etc.
│   └── utils/
│       ├── auth.py           # Token verification helpers
│       ├── email.py          # Mail collection write helpers
│       └── invoice.py        # Atomic invoice counter
├── firestore.rules            # Security rules
├── firestore.indexes.json     # Required composite indexes
├── storage.rules              # Firebase Storage rules (support screenshots)
└── firebase.json              # Project config
```

This is deployed independently to Firebase. The .exe never touches this code directly.

## 9. Security Summary

| Layer | Protection |
|-------|-----------|
| User auth | Firebase Authentication (email/password, rate-limited, brute-force protected) |
| API auth | Firebase ID tokens (JWT, 1-hour expiry, auto-refresh via refresh token) |
| Admin routes | Return 404 for non-admins; server-side role check on ALL admin Cloud Functions |
| Admin auth | Firebase ID token + Firestore role verification on every request |
| Device fingerprint | SHA256(motherboard + cpu + primary disk) with fallbacks for missing hardware |
| Offline grace | 3-day cached license (Fernet encrypted with machine-specific key) |
| Broker credentials | Fernet encryption with machine-specific key (existing, unchanged) |
| Razorpay webhooks | HMAC-SHA256 signature verification |
| Firestore | Security rules: users read own data, admin reads all, writes via Cloud Functions only |
| Debug endpoints | Gated behind debug_mode flag (off by default in production) |
| License keys | Format: BSALGO-XXXX-XXXX-XXXX (cryptographically random, server-generated) |
| Admin audit | All admin actions logged to admin_audit_log collection with who/what/when |
| Password reset | Server-generated temp password; admin never sees it |
| Client-side | Advisory checks only; server enforces all restrictions |
| Plan changes | Take effect on next startup only — never mid-trading-session |

## 10. Implementation Order

1. **Phase 1: Sanity cleanup** — version constant, gate debug endpoints, pin deps, gitignore updates
2. **Phase 2: Firebase setup** — create Firebase project, Firestore schema + rules + indexes, Cloud Functions (register, login, validate, activate/deactivate device, update_selected_indices, submit_support_ticket, get_plans), email trigger extension, Firebase Storage for screenshots
3. **Phase 3: Licensing client** — device_fingerprint.py, license_client.py (REST API calls), license_gate.py, license_cache.py, activation screen UI (create account / login / activate with key / logout)
4. **Phase 4: Admin dashboard** — admin middleware (404 for non-admins), admin login page, admin_api.py (proxy to Cloud Functions), 6-tab admin.html UI, CRUD operations, audit logging
5. **Phase 5: Razorpay** — create_order + payment_webhook Cloud Functions, plan selection UI in app, Razorpay JS checkout integration, payment polling, pre-expiry reminder scheduled function
6. **Phase 6: PyInstaller packaging** — BS_Algo.spec, test build, verify all bundled correctly, end-to-end test (register → login → validate → trade → upgrade → admin panel)
