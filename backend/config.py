from __future__ import annotations

import os
import socket
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_ROOT = Path(os.environ.get("WORKBENCH_DATA_DIR", str(BASE_DIR / "workspace_data"))).resolve()
PROJECTS_ROOT = Path(os.environ.get("WORKBENCH_PROJECTS_DIR", str(DATA_ROOT / "projects"))).resolve()
EXPORTS_ROOT = DATA_ROOT / "exports"
FRONTEND_DIST = BASE_DIR / "frontend" / "dist"

DEFAULT_HOST = os.environ.get("WORKBENCH_HOST", "0.0.0.0")
DEFAULT_PORT = int(os.environ.get("WORKBENCH_PORT", "8765"))
USD_TO_CNY_RATE = float(os.environ.get("WORKBENCH_USD_TO_CNY", "7.25"))


def ensure_dirs() -> None:
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)
    EXPORTS_ROOT.mkdir(parents=True, exist_ok=True)


from contextvars import ContextVar

CURRENT_REQUEST_BASE_URL: ContextVar[str] = ContextVar("CURRENT_REQUEST_BASE_URL", default="")


def detect_lan_ips() -> list[str]:
    """Detect non-loopback IPv4 addresses on LAN interfaces, prioritizing standard LAN subnets (192.168.x.x / 172.16-31.x.x)."""
    ips: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.2)
            s.connect(("8.8.8.8", 80))
            primary = s.getsockname()[0]
            if primary and not primary.startswith("127."):
                ips.append(primary)
    except Exception:
        pass

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            addr = info[4][0]
            if addr and not addr.startswith("127.") and addr not in ips:
                ips.append(addr)
    except Exception:
        pass

    # Prioritize physical LAN 192.168.x.x over virtual VPN/tunnel 10.x/198.18.x interfaces
    ips.sort(key=lambda ip: (0 if ip.startswith("192.168.") else (1 if ip.startswith("172.") else 2)))

    if not ips:
        ips.append("127.0.0.1")
    return ips
