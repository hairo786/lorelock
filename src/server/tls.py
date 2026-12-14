"""Built-in HTTPS/TLS certificate generation, inspection, and SSLContext helpers."""

from __future__ import annotations

import ipaddress
import os
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from .store import atomic_write_bytes, resolve_contained_path

DEFAULT_TLS_DIRNAME = "_tls"
DEFAULT_CERT_FILENAME = "server.crt"
DEFAULT_KEY_FILENAME = "server.key"


def _normalize_san_inputs(
    hostnames: list[str] | None = None,
    ip_addresses: list[str] | None = None,
) -> tuple[list[str], list[ipaddress.IPv4Address | ipaddress.IPv6Address]]:
    dns_names: list[str] = ["localhost"]
    seen_dns = {"localhost"}
    for host in hostnames or []:
        cleaned = str(host or "").strip()
        if not cleaned:
            continue
        try:
            ip_obj = ipaddress.ip_address(cleaned)
        except ValueError:
            lowered = cleaned.lower()
            if lowered not in seen_dns:
                seen_dns.add(lowered)
                dns_names.append(cleaned)
        else:
            ip_addresses = list(ip_addresses or []) + [str(ip_obj)]

    ip_objs: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [
        ipaddress.ip_address("127.0.0.1"),
        ipaddress.ip_address("::1"),
    ]
    seen_ips = {str(ip) for ip in ip_objs}
    for raw_ip in ip_addresses or []:
        cleaned = str(raw_ip or "").strip()
        if not cleaned:
            continue
        try:
            parsed = ipaddress.ip_address(cleaned)
        except ValueError:
            continue
        if str(parsed) not in seen_ips:
            seen_ips.add(str(parsed))
            ip_objs.append(parsed)

    return dns_names, ip_objs


def generate_self_signed_cert(
    cert_path: Path | str,
    key_path: Path | str,
    *,
    hostnames: list[str] | None = None,
    ip_addresses: list[str] | None = None,
    days: int = 365,
    common_name: str = "LoreLock Studio Local TLS",
) -> dict[str, Any]:
    """Generate a 2048-bit RSA self-signed X.509 certificate and private key atomically."""
    cert_out = Path(cert_path).resolve()
    key_out = Path(key_path).resolve()
    valid_days = max(1, int(days))

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "LoreLock Studio"),
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
        ]
    )

    dns_names, ip_objs = _normalize_san_inputs(hostnames, ip_addresses)
    san_entries: list[x509.GeneralName] = [x509.DNSName(name) for name in dns_names]
    san_entries.extend(x509.IPAddress(ip_obj) for ip_obj in ip_objs)

    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=valid_days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_encipherment=True,
                content_commitment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .sign(private_key, hashes.SHA256())
    )

    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    key_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )

    atomic_write_bytes(cert_out, cert_pem, backup=False)
    atomic_write_bytes(key_out, key_pem, backup=False)
    if os.name != "nt":
        try:
            os.chmod(key_out, 0o600)
        except OSError:
            pass

    return inspect_certificate(cert_out)


def inspect_certificate(cert_path: Path | str) -> dict[str, Any]:
    """Read an X.509 PEM certificate and return structured inspection metadata."""
    resolved = Path(cert_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"TLS certificate not found: {resolved}")

    cert = x509.load_pem_x509_certificate(resolved.read_bytes())
    sans: list[str] = []
    try:
        san_ext = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        for name in san_ext.value:
            sans.append(str(name.value))
    except x509.ExtensionNotFound:
        pass

    fp = cert.fingerprint(hashes.SHA256()).hex(":")
    return {
        "cert_path": str(resolved),
        "subject": cert.subject.rfc4514_string(),
        "issuer": cert.issuer.rfc4514_string(),
        "sans": sans,
        "not_before": cert.not_valid_before_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "not_after": cert.not_valid_after_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fingerprint_sha256": fp,
        "is_self_signed": cert.subject == cert.issuer,
    }


def build_ssl_context(cert_path: Path | str, key_path: Path | str) -> ssl.SSLContext:
    """Create a hardened TLS 1.2+ server SSLContext from PEM cert and private key."""
    cert_resolved = Path(cert_path).resolve()
    key_resolved = Path(key_path).resolve()
    if not cert_resolved.is_file():
        raise FileNotFoundError(f"TLS certificate file not found: {cert_resolved}")
    if not key_resolved.is_file():
        raise FileNotFoundError(f"TLS private key file not found: {key_resolved}")

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(cert_resolved), keyfile=str(key_resolved))
    return ctx


def ensure_tls_certificate(
    work_dir: Path | str,
    *,
    cert_path: Path | str | None = None,
    key_path: Path | str | None = None,
    hostnames: list[str] | None = None,
    ip_addresses: list[str] | None = None,
    days: int = 365,
) -> tuple[Path, Path, dict[str, Any]]:
    """Return `(cert_path, key_path, cert_info)`, generating a self-signed cert if missing."""
    work_resolved = Path(work_dir).resolve()
    if cert_path is not None and key_path is not None:
        resolved_cert = Path(cert_path).resolve()
        resolved_key = Path(key_path).resolve()
        if resolved_cert.is_file() and resolved_key.is_file():
            return resolved_cert, resolved_key, inspect_certificate(resolved_cert)
        info = generate_self_signed_cert(
            resolved_cert,
            resolved_key,
            hostnames=hostnames,
            ip_addresses=ip_addresses,
            days=days,
        )
        return resolved_cert, resolved_key, info

    if cert_path is not None or key_path is not None:
        raise ValueError("Provide both --tls-cert and --tls-key, or omit both to auto-generate.")

    tls_dir = resolve_contained_path(work_resolved, DEFAULT_TLS_DIRNAME)
    default_cert = resolve_contained_path(tls_dir, DEFAULT_CERT_FILENAME)
    default_key = resolve_contained_path(tls_dir, DEFAULT_KEY_FILENAME)

    if default_cert.is_file() and default_key.is_file():
        return default_cert, default_key, inspect_certificate(default_cert)

    info = generate_self_signed_cert(
        default_cert,
        default_key,
        hostnames=hostnames,
        ip_addresses=ip_addresses,
        days=days,
    )
    return default_cert, default_key, info
