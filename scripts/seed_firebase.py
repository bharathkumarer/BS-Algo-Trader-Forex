"""Seed Firebase with plan data. Run once to set up plans."""
import requests
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bs_algo.licensing.firebase_config import (
    AUTH_SIGN_UP_URL, AUTH_SIGN_IN_URL, FIRESTORE_BASE_URL, FIREBASE_API_KEY,
)

PLANS = [
    {"id": "free", "name": "Free", "price": 0, "max_indices": -1, "live_trading": False, "duration_days": 0, "priority_support": False, "sort_order": 0},
    {"id": "basic", "name": "Basic", "price": 499, "max_indices": 1, "live_trading": True, "duration_days": 30, "priority_support": False, "sort_order": 1},
    {"id": "essential", "name": "Essential", "price": 999, "max_indices": 2, "live_trading": True, "duration_days": 30, "priority_support": False, "sort_order": 2},
    {"id": "pro", "name": "Pro", "price": 1999, "max_indices": 3, "live_trading": True, "duration_days": 30, "priority_support": True, "sort_order": 3},
    {"id": "ultimate", "name": "Ultimate", "price": 2999, "max_indices": -1, "live_trading": True, "duration_days": 30, "priority_support": True, "sort_order": 4},
]

def create_plan(plan_data: dict, token: str):
    """Create a plan document in Firestore."""
    doc = {"fields": {
        "name": {"stringValue": plan_data["name"]},
        "price": {"integerValue": str(plan_data["price"])},
        "max_indices": {"integerValue": str(plan_data["max_indices"])},
        "live_trading": {"booleanValue": plan_data["live_trading"]},
        "duration_days": {"integerValue": str(plan_data["duration_days"])},
        "priority_support": {"booleanValue": plan_data["priority_support"]},
        "sort_order": {"integerValue": str(plan_data["sort_order"])},
    }}
    url = f"{FIRESTORE_BASE_URL}/plans?documentId={plan_data['id']}"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    resp = requests.post(url, json=doc, headers=headers, timeout=10)
    if resp.status_code in (200, 201):
        print(f"  Created plan: {plan_data['name']} (Rs.{plan_data['price']})")
    else:
        print(f"  Failed plan {plan_data['name']}: {resp.status_code} {resp.text[:100]}")

def make_admin(uid: str, token: str):
    """Set a user's role to super_admin."""
    url = f"{FIRESTORE_BASE_URL}/users/{uid}?updateMask.fieldPaths=role"
    doc = {"fields": {"role": {"stringValue": "super_admin"}}}
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    resp = requests.patch(url, json=doc, headers=headers, timeout=10)
    if resp.status_code == 200:
        print(f"  Role set to super_admin")
    else:
        print(f"  Failed to set role: {resp.status_code}")

def main():
    print("BS Algo Trader — Firebase Seed Script")
    print("=" * 40)

    email = input("Enter admin email: ").strip()
    password = input("Enter admin password (min 6 chars): ").strip()
    name = input("Enter admin name: ").strip()

    if len(password) < 6:
        print("Password must be at least 6 characters!")
        return

    # Try to login first (in case account already exists)
    print("\nChecking if account exists...")
    resp = requests.post(AUTH_SIGN_IN_URL, json={
        "email": email, "password": password, "returnSecureToken": True,
    }, timeout=15)
    data = resp.json()

    if "error" in data:
        # Account doesn't exist, create it
        print("Creating admin account...")
        resp = requests.post(AUTH_SIGN_UP_URL, json={
            "email": email, "password": password, "returnSecureToken": True,
        }, timeout=15)
        data = resp.json()
        if "error" in data:
            print(f"Error: {data['error']['message']}")
            return

        # Create Firestore profile
        uid = data["localId"]
        token = data["idToken"]
        from datetime import datetime
        now = datetime.utcnow().isoformat() + "Z"
        doc = {"fields": {
            "name": {"stringValue": name},
            "email": {"stringValue": email},
            "role": {"stringValue": "super_admin"},
            "plan": {"stringValue": "ultimate"},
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
        }}
        url = f"{FIRESTORE_BASE_URL}/users?documentId={uid}"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        resp2 = requests.post(url, json=doc, headers=headers, timeout=10)
        if resp2.status_code in (200, 201):
            print(f"  Admin account created: {email}")
        else:
            print(f"  Profile creation issue: {resp2.status_code}")
    else:
        uid = data["localId"]
        token = data["idToken"]
        print(f"Account exists, logging in as {email}")
        make_admin(uid, token)

    # Create plans
    print("\nCreating subscription plans...")
    for plan in PLANS:
        create_plan(plan, token)

    # Create app config
    print("\nSetting app config...")
    doc = {"fields": {
        "current_version": {"stringValue": "1.0.0"},
        "download_url": {"stringValue": ""},
    }}
    url = f"{FIRESTORE_BASE_URL}/app_config?documentId=release"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    resp = requests.post(url, json=doc, headers=headers, timeout=10)
    print(f"  App config: {'OK' if resp.status_code in (200, 201) else 'Already exists'}")

    print("\n" + "=" * 40)
    print("Seed complete! You can now run the app.")
    print(f"Admin login: {email}")

if __name__ == "__main__":
    main()
