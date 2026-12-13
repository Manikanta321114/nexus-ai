"""Encrypted API key vault using Fernet + Windows DPAPI master key protection."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import json
import os
import sys
from ctypes import wintypes
from pathlib import Path
from threading import RLock

from cryptography.fernet import Fernet, InvalidToken

from app.config import Settings, settings as default_settings


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_protect(raw_bytes: bytes) -> bytes:
    """Protect bytes using current Windows user DPAPI credentials."""
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    blob_in = _DataBlob(len(raw_bytes), ctypes.create_string_buffer(raw_bytes, len(raw_bytes)))
    blob_out = _DataBlob()
    if not crypt32.CryptProtectData(ctypes.byref(blob_in), "NEXUS_AI_MASTER_KEY", None, None, None, 0x01, ctypes.byref(blob_out)):
        raise RuntimeError("Windows DPAPI CryptProtectData failed.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _dpapi_unprotect(protected_bytes: bytes) -> bytes:
    """Unprotect Windows DPAPI-sealed bytes."""
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    blob_in = _DataBlob(len(protected_bytes), ctypes.create_string_buffer(protected_bytes, len(protected_bytes)))
    blob_out = _DataBlob()
    if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out)):
        raise RuntimeError("Windows DPAPI CryptUnprotectData failed.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def mask_api_key(raw_key: str) -> str:
    """Return a safe masked display form of an API key (never exposes full secret)."""
    cleaned = raw_key.strip()
    if len(cleaned) <= 8:
        return "*" * max(4, len(cleaned))
    if len(cleaned) <= 12:
        return f"{cleaned[:3]}...{cleaned[-3:]}"
    return f"{cleaned[:4]}...{cleaned[-4:]}"


class EncryptedKeyVault:
    """Manages Fernet-encrypted provider keys on disk while protecting the master key."""

    def __init__(self, app_settings: Settings | None = None) -> None:
        self._settings = app_settings or default_settings
        self._lock = RLock()
        self._storage_dir = self._settings.active_storage_dir
        self._vault_file = self._storage_dir / ".secrets.vault"
        self._dpapi_file = self._storage_dir / ".master.dpapi"
        self._fallback_key_file = self._storage_dir / ".master.key"
        self._storage_dir.mkdir(parents=True, exist_ok=True)
        self._master_key = self._load_or_init_master_key()
        self._fernet = Fernet(self._master_key)

    def _load_or_init_master_key(self) -> bytes:
        env_key = self._settings.nexus_master_key.strip()
        if env_key:
            key_bytes = env_key.encode("utf-8")
            # Validate valid Fernet key
            Fernet(key_bytes)
            return key_bytes

        # On Windows 11, protect auto-generated master key via Windows DPAPI
        if sys.platform == "win32":
            if self._dpapi_file.exists():
                protected = self._dpapi_file.read_bytes()
                raw_key = _dpapi_unprotect(protected)
                Fernet(raw_key)
                return raw_key
            new_key = Fernet.generate_key()
            protected = _dpapi_protect(new_key)
            self._dpapi_file.write_bytes(protected)
            return new_key

        # Non-Windows fallback with owner-only permissions
        if self._fallback_key_file.exists():
            raw_key = self._fallback_key_file.read_bytes().strip()
            Fernet(raw_key)
            return raw_key
        new_key = Fernet.generate_key()
        self._fallback_key_file.write_bytes(new_key)
        try:
            os.chmod(self._fallback_key_file, 0o600)
        except OSError:
            pass
        return new_key

    def master_key_protection_mode(self) -> str:
        if self._settings.nexus_master_key.strip():
            return "environment_variable"
        if sys.platform == "win32" and self._dpapi_file.exists():
            return "windows_dpapi"
        return "local_file_0600"

    def fingerprint(self, raw_key: str) -> str:
        """Compute keyed HMAC-SHA256 fingerprint for duplicate detection without revealing the secret."""
        digest = hmac.new(self._master_key, raw_key.strip().encode("utf-8"), hashlib.sha256).hexdigest()
        return digest

    def session_signing_secret(self) -> bytes:
        """Derive a dedicated HMAC secret for signed session cookies."""
        explicit = self._settings.nexus_session_secret.strip()
        if explicit:
            return explicit.encode("utf-8")
        return hashlib.sha256(self._master_key + b":nexus-session").digest()

    def _read_store(self) -> dict[str, str]:
        if not self._vault_file.exists():
            return {}
        raw = self._vault_file.read_text(encoding="utf-8").strip()
        if not raw:
            return {}
        data = json.loads(raw)
        if not isinstance(data, dict):
            return {}
        return {str(k): str(v) for k, v in data.items()}

    def _write_store(self, data: dict[str, str]) -> None:
        tmp = Path(f"{self._vault_file}.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(self._vault_file)
        try:
            os.chmod(self._vault_file, 0o600)
        except OSError:
            pass

    def store_key(self, key_id: str, raw_key: str) -> None:
        """Encrypt and save an API key by ID in .secrets.vault."""
        cleaned = raw_key.strip()
        if not cleaned:
            raise ValueError("API key cannot be empty.")
        token = self._fernet.encrypt(cleaned.encode("utf-8")).decode("utf-8")
        with self._lock:
            store = self._read_store()
            store[key_id] = token
            self._write_store(store)

    def get_key(self, key_id: str) -> str | None:
        """Decrypt and return an API key in backend memory only."""
        with self._lock:
            store = self._read_store()
            token = store.get(key_id)
        if not token:
            return None
        try:
            return self._fernet.decrypt(token.encode("utf-8")).decode("utf-8")
        except InvalidToken:
            return None

    def delete_key(self, key_id: str) -> bool:
        """Remove an API key permanently from .secrets.vault."""
        with self._lock:
            store = self._read_store()
            existed = key_id in store
            if existed:
                del store[key_id]
                self._write_store(store)
        return existed

    def has_key(self, key_id: str) -> bool:
        with self._lock:
            store = self._read_store()
            return key_id in store


# Thread-safe cache of EncryptedKeyVault singletons keyed by storage root & master-key fingerprint
_vault_cache_lock = RLock()
_vault_instances: dict[tuple[str, str], EncryptedKeyVault] = {}


def get_vault(app_settings: Settings | None = None) -> EncryptedKeyVault:
    cfg = app_settings or default_settings
    env_key = cfg.nexus_master_key.strip()
    env_fp = hashlib.sha256(env_key.encode("utf-8")).hexdigest()[:16] if env_key else ""
    cache_key = (str(cfg.active_storage_dir.resolve()), env_fp)
    with _vault_cache_lock:
        inst = _vault_instances.get(cache_key)
        if inst is None:
            inst = EncryptedKeyVault(cfg)
            _vault_instances[cache_key] = inst
        return inst


def reset_vault_cache() -> None:
    with _vault_cache_lock:
        _vault_instances.clear()
