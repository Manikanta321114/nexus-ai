"""Log redaction, SSRF protection, and safe error sanitization."""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from pathlib import Path
from urllib.parse import urlparse


SECRET_PATTERNS = [
    re.compile(r"(AIza[0-9A-Za-z\-_]{12,})"),
    re.compile(r"(AQ\.[0-9A-Za-z\-_\.]{16,})"),
    re.compile(r"(sk-(?:proj-|svcacct-|admin-)?[0-9A-Za-z\-_]{12,})"),
    re.compile(r"(hf_[0-9A-Za-z]{12,})"),
    re.compile(r"(Bearer\s+[0-9A-Za-z\-_\.]{12,})", re.IGNORECASE),
    re.compile(r"(x-goog-api-key['\":=\s]+[0-9A-Za-z\-_\.]{12,})", re.IGNORECASE),
]


def redact_secrets(text: str | None) -> str:
    """Scrub potential API keys and bearer tokens from logs or exception strings."""
    if not text:
        return ""
    cleaned = text
    for pattern in SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED_SECRET]", cleaned)
    return cleaned


class SecretRedactingFilter(logging.Filter):
    """Python logging filter that ensures raw API keys never enter terminal or file logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(a) if isinstance(a, str) else a for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def install_log_redaction() -> None:
    """Attach SecretRedactingFilter to root, uvicorn, and httpx loggers."""
    filt = SecretRedactingFilter()
    for logger_name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "nexus"):
        logger = logging.getLogger(logger_name)
        if not any(isinstance(f, SecretRedactingFilter) for f in logger.filters):
            logger.addFilter(filt)


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return True
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_disallowed_ip(ip_obj.ipv4_mapped)
    return False


def validate_external_base_url(url: str, allow_private: bool = False) -> str:
    """Validate an OpenAI-compatible base URL and block SSRF targets unless opted in."""
    cleaned = url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise ValueError("Base URL must be a valid http:// or https:// URL.")
    if parsed.username or parsed.password:
        raise ValueError("Base URL must not embed credentials or userinfo.")
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("Base URL is missing a valid hostname.")

    if not allow_private:
        if parsed.scheme != "https":
            raise ValueError("External custom provider URLs must use HTTPS.")
        if hostname.lower() in {"localhost", "127.0.0.1", "::1", "metadata.google.internal"}:
            raise ValueError("Private/loopback hosts are blocked for custom provider URLs.")
        try:
            addr_infos = socket.getaddrinfo(hostname, None)
        except socket.gaierror as exc:
            raise ValueError(f"Could not resolve hostname '{hostname}'.") from exc

        for info in addr_infos:
            ip_str = info[4][0].split("%")[0]
            ip_obj = ipaddress.ip_address(ip_str)
            if _is_disallowed_ip(ip_obj):
                raise ValueError(
                    f"Blocked non-public IP resolution ({ip_str}) for custom provider URL."
                )

    return cleaned


def ensure_path_within_storage(candidate_path: Path, storage_root: Path) -> Path:
    """Verify a stored file path resolves strictly inside the configured storage directory."""
    root = storage_root.resolve()
    target = candidate_path.resolve()
    if not target.is_relative_to(root):
        raise ValueError("Storage path escapes allowed storage directory.")
    return target
