"""Encrypted local cache for offline license validation grace period."""
import json
import os
import logging
import base64
import platform
from datetime import datetime, timedelta
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

logger = logging.getLogger("bs_algo.licensing")
CACHE_FILE = "data/license_cache.enc"
GRACE_PERIOD_DAYS = 3

def _get_cache_key() -> bytes:
    machine_id = f"{platform.node()}:{platform.machine()}:{os.getlogin()}"
    salt = machine_id.encode("utf-8")
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=480000)
    return base64.urlsafe_b64encode(kdf.derive(b"bs_algo_license_cache_v1"))

def save_cache(data: dict):
    try:
        data["validated_at"] = datetime.utcnow().isoformat()
        raw = json.dumps(data).encode("utf-8")
        fernet = Fernet(_get_cache_key())
        encrypted = fernet.encrypt(raw)
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE, "wb") as f:
            f.write(encrypted)
    except Exception as e:
        logger.warning(f"Failed to save license cache: {e}")

def load_cache():
    if not os.path.exists(CACHE_FILE):
        return None
    try:
        with open(CACHE_FILE, "rb") as f:
            encrypted = f.read()
        fernet = Fernet(_get_cache_key())
        raw = fernet.decrypt(encrypted)
        data = json.loads(raw.decode("utf-8"))
        validated_at = datetime.fromisoformat(data.get("validated_at", ""))
        if datetime.utcnow() - validated_at > timedelta(days=GRACE_PERIOD_DAYS):
            return None
        return data
    except Exception as e:
        logger.warning(f"Failed to load license cache: {e}")
        return None

def clear_cache():
    try:
        if os.path.exists(CACHE_FILE):
            os.remove(CACHE_FILE)
    except Exception:
        pass
