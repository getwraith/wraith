"""Minimal OpenID Connect (Authorization Code + PKCE) helpers."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import requests
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa


class OIDCError(ValueError):
    pass


def _csv_env(name: str) -> List[str]:
    return [part.strip() for part in os.getenv(name, "").split(",") if part.strip()]


@dataclass
class OIDCConfig:
    enabled: bool = False
    issuer: str = ""
    client_id: str = ""
    client_secret: str = ""
    scopes: str = "openid profile email"
    button_label: str = "Sign in with SSO"
    redirect_uri: str = ""
    default_role: str = "viewer"
    admin_groups: List[str] = field(default_factory=list)
    operator_groups: List[str] = field(default_factory=list)
    allowed_domains: List[str] = field(default_factory=list)
    auto_provision: bool = True
    groups_claim: str = "groups"
    active_claim: str = ""

    @classmethod
    def from_env(cls) -> "OIDCConfig":
        issuer = os.getenv("OIDC_ISSUER", "").strip().rstrip("/")
        client_id = os.getenv("OIDC_CLIENT_ID", "").strip()
        client_secret = os.getenv("OIDC_CLIENT_SECRET", "").strip()
        public = os.getenv("WRAITH_PUBLIC_URL", "").strip().rstrip("/")
        return cls(
            enabled=os.getenv("OIDC_ENABLED", "0").lower() in ("1", "true", "yes", "on") and bool(issuer and client_id),
            issuer=issuer,
            client_id=client_id,
            client_secret=client_secret,
            scopes=os.getenv("OIDC_SCOPES", "openid profile email"),
            button_label=os.getenv("OIDC_BUTTON_LABEL", "Sign in with SSO"),
            redirect_uri=f"{public}/api/v1/auth/oidc/callback" if public else "",
            default_role=os.getenv("OIDC_DEFAULT_ROLE", "viewer"),
            admin_groups=_csv_env("OIDC_ADMIN_GROUPS"),
            operator_groups=_csv_env("OIDC_OPERATOR_GROUPS"),
            allowed_domains=_csv_env("OIDC_ALLOWED_EMAIL_DOMAINS"),
            auto_provision=os.getenv("OIDC_AUTO_PROVISION", "1").lower() in ("1", "true", "yes", "on"),
            groups_claim=os.getenv("OIDC_GROUPS_CLAIM", "groups"),
            active_claim=os.getenv("OIDC_ACTIVE_CLAIM", "").strip(),
        )


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode_b64url(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def pkce_pair() -> tuple[str, str]:
    verifier = _b64url(os.urandom(48))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def authorize_url(cfg: OIDCConfig, discovery: Dict[str, Any], state: str, nonce: str, challenge: str) -> str:
    params = {
        "response_type": "code",
        "client_id": cfg.client_id,
        "redirect_uri": cfg.redirect_uri,
        "scope": cfg.scopes,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    endpoint = discovery.get("authorization_endpoint")
    if not endpoint:
        raise OIDCError("OIDC provider did not advertise an authorization endpoint.")
    return f"{endpoint}?{urlencode(params)}"


_discovery_cache: Dict[str, Dict[str, Any]] = {}


def discover(cfg: OIDCConfig) -> Dict[str, Any]:
    if cfg.issuer in _discovery_cache:
        return _discovery_cache[cfg.issuer]
    response = requests.get(cfg.issuer + "/.well-known/openid-configuration", timeout=10)
    response.raise_for_status()
    data = response.json()
    if not data.get("authorization_endpoint") or not data.get("token_endpoint") or not data.get("jwks_uri"):
        raise OIDCError("OIDC discovery document is incomplete.")
    _discovery_cache[cfg.issuer] = data
    return data


def exchange_code(cfg: OIDCConfig, discovery: Dict[str, Any], code: str, verifier: str) -> Dict[str, Any]:
    payload = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": cfg.redirect_uri,
        "client_id": cfg.client_id,
        "code_verifier": verifier,
    }
    if cfg.client_secret:
        payload["client_secret"] = cfg.client_secret
    response = requests.post(discovery["token_endpoint"], data=payload, timeout=10)
    if response.status_code != 200:
        raise OIDCError(f"Token exchange failed with HTTP {response.status_code}.")
    return response.json()


def _verify_signature(jwk: Dict[str, Any], signing_input: bytes, signature: bytes, alg: str) -> None:
    if jwk.get("kty") != "RSA" or alg not in ("RS256", "RS384", "RS512"):
        raise OIDCError("Unsupported ID token signing algorithm.")
    n = int.from_bytes(_decode_b64url(jwk["n"]), "big")
    e = int.from_bytes(_decode_b64url(jwk["e"]), "big")
    public_key = rsa.RSAPublicNumbers(e, n).public_key()
    digest = {"RS256": hashes.SHA256(), "RS384": hashes.SHA384(), "RS512": hashes.SHA512()}[alg]
    try:
        public_key.verify(signature, signing_input, padding.PKCS1v15(), digest)
    except Exception as exc:
        raise OIDCError("ID token signature is invalid.") from exc


def validate_id_token(cfg: OIDCConfig, jwks: Dict[str, Any], id_token: str, nonce: str, now: Optional[float] = None) -> Dict[str, Any]:
    try:
        header_b64, payload_b64, signature_b64 = id_token.split(".")
    except ValueError as exc:
        raise OIDCError("Malformed ID token.") from exc
    header = json.loads(_decode_b64url(header_b64))
    claims = json.loads(_decode_b64url(payload_b64))
    alg = header.get("alg", "")
    keys = jwks.get("keys") or []
    jwk = next((key for key in keys if key.get("kid") == header.get("kid")), None)
    if jwk is None and len(keys) == 1:
        jwk = keys[0]
    if jwk is None:
        raise OIDCError("No matching JWKS key for ID token.")
    _verify_signature(jwk, f"{header_b64}.{payload_b64}".encode("ascii"), _decode_b64url(signature_b64), alg)
    current = time.time() if now is None else now
    if str(claims.get("iss", "")).rstrip("/") != cfg.issuer:
        raise OIDCError("ID token issuer mismatch.")
    aud = claims.get("aud")
    audiences = aud if isinstance(aud, list) else [aud]
    if cfg.client_id not in audiences:
        raise OIDCError("ID token audience mismatch.")
    if float(claims.get("exp", 0)) < current - 60:
        raise OIDCError("ID token has expired.")
    if float(claims.get("iat", current)) > current + 120:
        raise OIDCError("ID token issued in the future.")
    if claims.get("nonce") != nonce:
        raise OIDCError("ID token nonce mismatch.")
    return claims


def fetch_jwks(discovery: Dict[str, Any]) -> Dict[str, Any]:
    response = requests.get(discovery["jwks_uri"], timeout=10)
    response.raise_for_status()
    return response.json()


def role_from_claims(cfg: OIDCConfig, claims: Dict[str, Any], existing_role: Optional[str] = None) -> str:
    groups = claims.get(cfg.groups_claim) or []
    if isinstance(groups, str):
        groups = [groups]
    groups = {str(group) for group in groups}
    if groups & set(cfg.admin_groups):
        return "admin"
    if groups & set(cfg.operator_groups):
        return "operator"
    if existing_role in ("viewer", "operator", "admin"):
        return existing_role
    return cfg.default_role if cfg.default_role in ("viewer", "operator", "admin") else "viewer"


def check_email_domain(cfg: OIDCConfig, claims: Dict[str, Any]) -> None:
    if claims.get("email_verified") is False:
        raise OIDCError("Email address is not verified.")
    if cfg.allowed_domains:
        email = str(claims.get("email") or "").lower()
        domain = email.rsplit("@", 1)[-1] if "@" in email else ""
        if domain not in {item.lower() for item in cfg.allowed_domains}:
            raise OIDCError("Email domain is not allowed.")


def claims_mark_deprovisioned(cfg: OIDCConfig, claims: Dict[str, Any]) -> bool:
    """Return True when the configured IdP lifecycle claim marks the account inactive."""
    if not cfg.active_claim or cfg.active_claim not in claims:
        return False
    value = claims.get(cfg.active_claim)
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value == 0
    return str(value).strip().lower() in ("false", "0", "inactive", "disabled", "deprovisioned", "suspended", "terminated")
