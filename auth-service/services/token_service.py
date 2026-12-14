"""JWT token creation and verification.

Algorithm selection (automatic):
  • RS256 — when JWT_PRIVATE_KEY_B64 + JWT_PUBLIC_KEY_B64 are set in config.
             Private key signs; public key (served via JWKS) verifies.
             Resource servers can verify without sharing any secret.
  • HS256 — fallback when no RSA keys are configured (legacy / dev mode).

Key rotation: each token carries a `kid` claim.  Rotate by deploying a new key
pair with a different JWT_KEY_ID while the old key's public key remains in JWKS.
"""
import base64
import hashlib
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, Optional
from uuid import UUID

from jose import JWTError, jwt

from config import get_settings

settings = get_settings()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _signing_key() -> str:
    """Return the appropriate signing key for the configured algorithm."""
    if settings.JWT_PRIVATE_KEY:
        return settings.JWT_PRIVATE_KEY
    return settings.JWT_SECRET_KEY


def _verification_key() -> str:
    if settings.JWT_PUBLIC_KEY:
        return settings.JWT_PUBLIC_KEY
    return settings.JWT_SECRET_KEY


def _algorithm() -> str:
    return settings.EFFECTIVE_JWT_ALGORITHM


def _extra_headers() -> dict:
    if settings.JWT_PRIVATE_KEY and settings.JWT_KEY_ID:
        return {"kid": settings.JWT_KEY_ID}
    return {}


def build_jwk() -> Optional[dict]:
    """Return the current RS256 public key as a JWK dict, or None for HS256."""
    if not settings.JWT_PUBLIC_KEY:
        return None
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    key = load_pem_public_key(settings.JWT_PUBLIC_KEY.encode())
    numbers = key.public_numbers()

    def _b64url(n: int) -> str:
        byte_len = (n.bit_length() + 7) // 8
        return base64.urlsafe_b64encode(n.to_bytes(byte_len, "big")).rstrip(b"=").decode()

    return {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": settings.JWT_KEY_ID,
        "n": _b64url(numbers.n),
        "e": _b64url(numbers.e),
    }


# ---------------------------------------------------------------------------
# Public service class
# ---------------------------------------------------------------------------

class TokenService:

    @staticmethod
    def create_access_token(
        user_id: UUID,
        organization_id: Optional[UUID],
        roles: list,
        email: Optional[str] = None,
        aud: Optional[str] = None,
        *,
        name: Optional[str] = None,
        picture: Optional[str] = None,
        email_verified: bool = False,
        org_role: Optional[str] = None,
        permissions: Optional[list] = None,
        product_admin: bool = False,
        expires_delta: Optional[timedelta] = None,
        auth_time: Optional[int] = None,
    ) -> str:
        """``aud`` should be the OAuth client_id for tokens issued via /oauth/token.
        Omit it (or pass None) for authYantra's own first-party session tokens —
        it defaults to authYantra's own issuer, meaning "audience: authYantra itself".
        """
        if expires_delta is None:
            expires_delta = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
        data: Dict[str, Any] = {
            "sub": str(user_id),
            "org_id": str(organization_id) if organization_id else None,
            "roles": roles,
            "type": "access",
            "iss": settings.ISSUER,
            "aud": aud or settings.ISSUER,
        }
        if email:
            data["email"] = email
        if name:
            data["name"] = name
        if picture:
            data["picture"] = picture
        if email_verified:
            data["email_verified"] = True
        if org_role:
            data["org_role"] = org_role
        if permissions is not None:
            data["permissions"] = permissions
        if product_admin:
            data["product_admin"] = True
        if auth_time:
            data["auth_time"] = auth_time
        return TokenService._create_token(data=data, expires_delta=expires_delta)

    @staticmethod
    def create_refresh_token(
        user_id: UUID,
        organization_id: Optional[UUID],
        aud: Optional[str] = None,
    ) -> str:
        expires_delta = timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
        return TokenService._create_token(
            data={
                "sub": str(user_id),
                "org_id": str(organization_id) if organization_id else None,
                "type": "refresh",
                "iss": settings.ISSUER,
                "aud": aud or settings.ISSUER,
            },
            expires_delta=expires_delta,
        )

    @staticmethod
    def _create_token(data: Dict[str, Any], expires_delta: timedelta) -> str:
        to_encode = data.copy()
        now = datetime.utcnow()
        to_encode.update({"exp": now + expires_delta, "iat": now, "jti": uuid.uuid4().hex})
        headers = _extra_headers()
        return jwt.encode(
            to_encode,
            _signing_key(),
            algorithm=_algorithm(),
            headers=headers or None,
        )

    # Tokens now carry `iss`/`aud` (added for external OIDC resource servers like
    # WorthWise/docParse, which verify those claims themselves). authYantra's own
    # internal verification stays claim-agnostic — it only cares about `sub`/`type`/
    # `exp` — so audience/issuer checking must be explicitly disabled here, since
    # python-jose raises JWTClaimsError for any `aud`/`iss` claim present in the
    # token unless the caller opts into verifying it.
    _DECODE_OPTIONS = {"verify_aud": False, "verify_iss": False}

    @staticmethod
    def verify_token(token: str) -> Optional[Dict[str, Any]]:
        """Verify token.  Tries RS256 first (if keys configured), then HS256."""
        alg = _algorithm()
        try:
            return jwt.decode(
                token, _verification_key(), algorithms=[alg], options=TokenService._DECODE_OPTIONS
            )
        except JWTError:
            pass
        # During migration a server may have RS256 configured but still receive
        # old HS256 tokens issued before the key switch.
        if alg == "RS256":
            try:
                return jwt.decode(
                    token, settings.JWT_SECRET_KEY, algorithms=["HS256"], options=TokenService._DECODE_OPTIONS
                )
            except JWTError:
                pass
        return None

    @staticmethod
    def verify_access_token(token: str) -> Optional[Dict[str, Any]]:
        payload = TokenService.verify_token(token)
        if payload is None or payload.get("type") != "access":
            return None
        return payload

    @staticmethod
    def verify_refresh_token(token: str) -> Optional[Dict[str, Any]]:
        payload = TokenService.verify_token(token)
        if payload is None or payload.get("type") != "refresh":
            return None
        return payload

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    @staticmethod
    def get_token_from_header(authorization: str) -> Optional[str]:
        try:
            scheme, token = authorization.split()
            if scheme.lower() != "bearer":
                return None
            return token
        except ValueError:
            return None
