from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import os
import secrets
import sys
from pathlib import Path
from cryptography.fernet import Fernet

from backend.config import DATA_ROOT, ensure_dirs


def _user_vault_dir() -> Path:
    """OS-protected user-local vault directory outside exported project folders."""
    if sys.platform == "win32":
        appdata = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        vault = Path(appdata) / "AigcFashionWorkbench" / "vault"
    else:
        vault = Path.home() / ".config" / "aigc-fashion-workbench" / "vault"
    vault.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(vault, 0o700)
    except Exception:
        pass
    return vault


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _win32_dpapi_encrypt(raw: bytes) -> str:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(raw, len(raw))
    blob_in = _DATA_BLOB(len(raw), buf)
    blob_out = _DATA_BLOB()
    if not crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "AigcFashionWorkbenchKey",
        None,
        None,
        None,
        0x01,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(blob_out),
    ):
        raise RuntimeError("Windows DPAPI encryption failed")
    try:
        encrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        return "dpapi:" + base64.b64encode(encrypted).decode("ascii")
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _win32_dpapi_decrypt(token: str) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    raw = base64.b64decode(token.removeprefix("dpapi:"))
    buf = ctypes.create_string_buffer(raw, len(raw))
    blob_in = _DATA_BLOB(len(raw), buf)
    blob_out = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0x01,
        ctypes.byref(blob_out),
    ):
        raise RuntimeError("Windows DPAPI decryption failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _get_fernet() -> Fernet:
    key_file = _user_vault_dir() / "master.key"
    if not key_file.exists():
        key = Fernet.generate_key()
        key_file.write_bytes(key)
        try:
            os.chmod(key_file, 0o600)
        except Exception:
            pass
    return Fernet(key_file.read_bytes().strip())


def encrypt_secret(plaintext: str) -> str:
    """Encrypt API key using Windows DPAPI on Windows or OS-local Fernet key elsewhere.
    Never stores plaintext API keys on disk.
    """
    if not plaintext:
        return ""
    data = plaintext.encode("utf-8")
    if sys.platform == "win32":
        try:
            return _win32_dpapi_encrypt(data)
        except Exception:
            pass
    token = _get_fernet().encrypt(data).decode("ascii")
    return "fernet:" + token


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt API key for internal provider adapter outbound calls ONLY.
    Never return this value via MCP or public HTTP responses.
    """
    if not ciphertext:
        return ""
    if ciphertext.startswith("dpapi:") and sys.platform == "win32":
        return _win32_dpapi_decrypt(ciphertext).decode("utf-8")
    if ciphertext.startswith("fernet:"):
        raw_token = ciphertext.removeprefix("fernet:").encode("ascii")
        return _get_fernet().decrypt(raw_token).decode("utf-8")
    return ""


def mask_secret_hint(plaintext: str) -> str:
    """Create non-reversible UI hint such as 'sk-****9a2f'. Never exposed to MCP."""
    if not plaintext:
        return ""
    s = plaintext.strip()
    if len(s) <= 6:
        return "*" * len(s)
    return f"{s[:3]}****{s[-4:]}"


def get_or_create_mcp_token() -> str:
    """Load or generate persistent LAN MCP Bearer token."""
    env_tok = os.environ.get("WORKBENCH_MCP_TOKEN", "").strip()
    if env_tok:
        return env_tok
    ensure_dirs()
    token_file = DATA_ROOT / "mcp_token.secret"
    if token_file.exists():
        existing = token_file.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    new_tok = "wb_mcp_" + secrets.token_urlsafe(24)
    token_file.write_text(new_tok, encoding="utf-8")
    try:
        os.chmod(token_file, 0o600)
    except Exception:
        pass
    return new_tok


def rotate_mcp_token(custom_token: str | None = None) -> str:
    ensure_dirs()
    token_file = DATA_ROOT / "mcp_token.secret"
    new_tok = (custom_token or "").strip() or ("wb_mcp_" + secrets.token_urlsafe(24))
    token_file.write_text(new_tok, encoding="utf-8")
    try:
        os.chmod(token_file, 0o600)
    except Exception:
        pass
    return new_tok


def verify_mcp_token(candidate: str | None) -> bool:
    if not candidate:
        return False
    expected = get_or_create_mcp_token()
    return secrets.compare_digest(candidate.strip(), expected)
