"""Generate a stable hardware fingerprint for device identification."""
import hashlib
import subprocess
import platform
import logging

logger = logging.getLogger("bs_algo.licensing")

def _wmi_query(wmi_class: str, field: str) -> str:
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
    parts = []
    mb = _wmi_query("Win32_BaseBoard", "SerialNumber")
    if mb and mb.strip() not in ("", "To be filled by O.E.M.", "Default string", "None"):
        parts.append(mb.strip())
    cpu = _wmi_query("Win32_Processor", "ProcessorId")
    if cpu:
        parts.append(cpu.strip())
    disk = _wmi_query("Win32_DiskDrive WHERE Index=0", "SerialNumber")
    if disk:
        parts.append(disk.strip())
    if len([p for p in parts if p]) < 2:
        parts.append(platform.node())
    raw = "|".join(p or "" for p in parts)
    return hashlib.sha256(raw.encode()).hexdigest()

def get_device_name() -> str:
    return platform.node()
