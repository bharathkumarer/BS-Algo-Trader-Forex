"""License gate — enforces plan restrictions across the app."""
import logging
from typing import Optional

logger = logging.getLogger("bs_algo.licensing")
ALL_INDICES = ["NIFTY 50", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"]

class LicenseGate:
    def __init__(self):
        self.plan = "free"
        self.plan_status = None
        self.role = "user"
        self.email = None
        self.expiry = None
        self.indices_allowed = list(ALL_INDICES)
        self.live_trading = False
        self.logged_in = False
        self._read_only = False

    def update(self, profile: dict):
        self.plan = profile.get("plan", "free") or "free"
        self.plan_status = profile.get("plan_status")
        self.role = profile.get("role", "user")
        self.email = profile.get("email")
        self.expiry = profile.get("plan_expiry")
        self.logged_in = True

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
        if self.plan == "free":
            self.live_trading = False
            self.indices_allowed = list(ALL_INDICES)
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

    def is_read_only(self):
        return self._read_only

    def is_live_trading_allowed(self):
        return self.live_trading and not self._read_only

    def get_allowed_indices(self):
        if self._read_only:
            return []
        return self.indices_allowed

    def get_plan_display(self):
        if not self.logged_in:
            return ""
        display = self.plan.upper() if self.plan else "FREE"
        if self._read_only:
            display += " (EXPIRED)"
        return display

    def is_admin(self):
        return self.role in ("super_admin", "admin")

    def reset(self):
        self.__init__()

license_gate = LicenseGate()
