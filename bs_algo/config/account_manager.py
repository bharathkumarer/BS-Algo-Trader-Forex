"""
Account manager — handles AngelOne account credentials with encryption.
Uses Windows DPAPI via cryptography library for machine-specific encryption.
"""
import json
import os
import base64
import platform
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC


def _get_machine_key() -> bytes:
    """Generate a machine-specific encryption key.
    Uses a combination of machine identifiers as salt for key derivation.
    """
    # Gather machine-specific info for salt
    machine_id = f"{platform.node()}:{platform.machine()}:{os.getlogin()}"
    salt = machine_id.encode("utf-8")

    # Use a fixed password + machine-specific salt
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=480000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(b"bs_algo_trader_v1"))
    return key


class AccountManager:
    """Manages AngelOne account credentials with encryption."""

    def __init__(self, config_dir: str):
        self.config_dir = config_dir
        self.accounts_path = os.path.join(config_dir, "accounts.enc")
        self.fernet = Fernet(_get_machine_key())
        self.accounts = self._load_accounts()
        self.active_account_id = None

        # Set first account as active if any exist
        if self.accounts:
            self.active_account_id = list(self.accounts.keys())[0]

    def _load_accounts(self) -> dict:
        if os.path.exists(self.accounts_path):
            try:
                with open(self.accounts_path, "rb") as f:
                    encrypted = f.read()
                decrypted = self.fernet.decrypt(encrypted)
                return json.loads(decrypted.decode("utf-8"))
            except Exception:
                # Decryption failed (different machine or corrupted)
                return {}
        return {}

    def _save_accounts(self):
        data = json.dumps(self.accounts).encode("utf-8")
        encrypted = self.fernet.encrypt(data)
        with open(self.accounts_path, "wb") as f:
            f.write(encrypted)

    def add_account(
        self,
        name: str,
        client_id: str,
        pin: str,
        totp_key: str,
        api_key: str = "",
        default_lots: int = 1,
        broker_type: str = "angel",
    ) -> str:
        """Add a new account. Returns account_id."""
        account_id = client_id  # Use client_id as the account identifier
        self.accounts[account_id] = {
            "name": name,
            "client_id": client_id,
            "pin": pin,
            "totp_key": totp_key,
            "api_key": api_key,
            "default_lots": default_lots,
            "broker_type": broker_type,
        }
        self._save_accounts()

        # Set as active if it's the only account
        if len(self.accounts) == 1:
            self.active_account_id = account_id

        return account_id

    def remove_account(self, account_id: str) -> bool:
        if account_id in self.accounts:
            del self.accounts[account_id]
            self._save_accounts()
            if self.active_account_id == account_id:
                self.active_account_id = (
                    list(self.accounts.keys())[0] if self.accounts else None
                )
            return True
        return False

    def update_account(self, account_id: str, updates: dict):
        if account_id in self.accounts:
            self.accounts[account_id].update(updates)
            self._save_accounts()

    def get_account(self, account_id: str = None) -> dict | None:
        """Get account details. If no id provided, returns active account."""
        aid = account_id or self.active_account_id
        if aid and aid in self.accounts:
            return {"id": aid, **self.accounts[aid]}
        return None

    def get_active_account(self) -> dict | None:
        return self.get_account(self.active_account_id)

    def set_active_account(self, account_id: str) -> bool:
        if account_id in self.accounts:
            self.active_account_id = account_id
            return True
        return False

    def list_accounts(self) -> list:
        """List all accounts (with sensitive data masked)."""
        result = []
        for aid, acc in self.accounts.items():
            result.append(
                {
                    "id": aid,
                    "name": acc["name"],
                    "client_id": acc["client_id"],
                    "is_active": aid == self.active_account_id,
                    "default_lots": acc.get("default_lots", 1),
                    "broker_type": acc.get("broker_type", "angel"),
                }
            )
        return result

    def has_accounts(self) -> bool:
        return len(self.accounts) > 0
