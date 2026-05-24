"""
Async email service using aiosmtplib + Jinja2 templates.

Supports:
  - GoDaddy Workspace Email  (SMTP_HOST=smtpout.secureserver.net, SMTP_PORT=465, SMTP_USE_SSL=true)
  - Microsoft 365             (SMTP_HOST=smtp.office365.com,       SMTP_PORT=587, SMTP_USE_TLS=true)
  - Google Workspace          (SMTP_HOST=smtp.gmail.com,           SMTP_PORT=587, SMTP_USE_TLS=true)

Per-org branding:
  Pass org_name, org_logo_url, and brand_color to any send_* helper.
  Defaults fall back to the global authYantra identity.
"""
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Dict, Optional

import aiosmtplib

try:
    from jinja2 import Environment, FileSystemLoader, select_autoescape
    _JINJA_AVAILABLE = True
except ImportError:
    _JINJA_AVAILABLE = False

from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

_TEMPLATE_DIR = Path(__file__).parent.parent / "templates" / "email"

if _JINJA_AVAILABLE and _TEMPLATE_DIR.exists():
    _jinja_env = Environment(
        loader=FileSystemLoader(str(_TEMPLATE_DIR)),
        autoescape=select_autoescape(["html"]),
    )
else:
    _jinja_env = None
    if not _JINJA_AVAILABLE:
        logger.warning("Jinja2 not installed — email templates unavailable, falling back to plain text")


# ── Default branding ──────────────────────────────────────────────────────────

_DEFAULT_BRAND = {
    "org_name": settings.EMAIL_FROM_NAME or "authYantra",
    "org_logo_url": None,
    "brand_color": "#4f46e5",
    "app_url": settings.FRONTEND_URL,
}


def _render(template_name: str, context: Dict[str, Any]) -> str:
    """Render a Jinja2 template with merged branding defaults."""
    if _jinja_env is None:
        # Minimal fallback — callers must supply plain_text separately
        return ""
    merged = {**_DEFAULT_BRAND, **context}
    return _jinja_env.get_template(template_name).render(**merged)


def _brand(
    org_name: Optional[str],
    org_logo_url: Optional[str],
    brand_color: Optional[str],
) -> Dict[str, Any]:
    return {
        "org_name": org_name or _DEFAULT_BRAND["org_name"],
        "org_logo_url": org_logo_url or _DEFAULT_BRAND["org_logo_url"],
        "brand_color": brand_color or _DEFAULT_BRAND["brand_color"],
        "app_url": settings.FRONTEND_URL,
    }


# ── Core send helper ──────────────────────────────────────────────────────────

async def send_email(
    to_email: str,
    subject: str,
    html_body: str,
    text_body: Optional[str] = None,
) -> bool:
    """
    Send an email via configured SMTP.
    Returns True on success, False on failure (never raises — logs the error).
    """
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"{settings.EMAIL_FROM_NAME} <{settings.EMAIL_FROM}>"
    msg["To"] = to_email

    if text_body:
        msg.attach(MIMEText(text_body, "plain"))
    if html_body:
        msg.attach(MIMEText(html_body, "html"))

    try:
        await aiosmtplib.send(
            msg,
            hostname=settings.SMTP_HOST,
            port=settings.SMTP_PORT,
            username=settings.SMTP_USERNAME,
            password=settings.SMTP_PASSWORD,
            use_tls=settings.SMTP_USE_SSL,
            start_tls=settings.SMTP_USE_TLS,
        )
        logger.info("Email sent to %s (subject: %s)", to_email, subject)
        return True
    except Exception as exc:
        logger.error("Failed to send email to %s: %s", to_email, exc)
        return False


# ── Typed senders ─────────────────────────────────────────────────────────────

async def send_password_reset_email(
    to_email: str,
    reset_link: str,
    org_name: Optional[str] = None,
    org_logo_url: Optional[str] = None,
    brand_color: Optional[str] = None,
) -> bool:
    subject = f"Reset your {org_name or 'authYantra'} password"
    ctx = {
        **_brand(org_name, org_logo_url, brand_color),
        "subject": subject,
        "reset_link": reset_link,
    }
    html_body = _render("password_reset.html", ctx)
    text_body = (
        f"Reset your password\n\n"
        f"Click the link below (valid for 1 hour):\n{reset_link}\n\n"
        f"If you didn't request this, ignore this email."
    )
    return await send_email(to_email, subject, html_body, text_body)


async def send_account_locked_email(
    to_email: str,
    lockout_minutes: int = 15,
    org_name: Optional[str] = None,
    org_logo_url: Optional[str] = None,
    brand_color: Optional[str] = None,
) -> bool:
    subject = f"{org_name or 'authYantra'}: Your account has been temporarily locked"
    ctx = {
        **_brand(org_name, org_logo_url, brand_color),
        "subject": subject,
        "lockout_minutes": lockout_minutes,
    }
    html_body = _render("account_locked.html", ctx)
    text_body = (
        f"Your account has been temporarily locked for {lockout_minutes} minutes "
        f"due to multiple failed login attempts.\n\n"
        f"If this was not you, please reset your password immediately."
    )
    return await send_email(to_email, subject, html_body, text_body)


async def send_invite_email(
    to_email: str,
    org_name: str,
    invite_link: str,
    role: str = "member",
    expires_hours: int = 72,
    org_logo_url: Optional[str] = None,
    brand_color: Optional[str] = None,
) -> bool:
    subject = f"You've been invited to join {org_name} on authYantra"
    ctx = {
        **_brand(org_name, org_logo_url, brand_color),
        "subject": subject,
        "invite_link": invite_link,
        "role": role,
        "expires_hours": expires_hours,
    }
    html_body = _render("invite.html", ctx)
    text_body = (
        f"You've been invited to join {org_name} as {role}.\n\n"
        f"Accept your invite: {invite_link}\n\n"
        f"This invite expires in {expires_hours} hours."
    )
    return await send_email(to_email, subject, html_body, text_body)


async def send_welcome_email(
    to_email: str,
    display_name: Optional[str] = None,
    login_url: Optional[str] = None,
    org_name: Optional[str] = None,
    org_logo_url: Optional[str] = None,
    brand_color: Optional[str] = None,
) -> bool:
    name = org_name or "authYantra"
    subject = f"Welcome to {name}"
    ctx = {
        **_brand(org_name, org_logo_url, brand_color),
        "subject": subject,
        "display_name": display_name,
        "email": to_email,
        "login_url": login_url or settings.FRONTEND_URL,
    }
    html_body = _render("welcome.html", ctx)
    text_body = (
        f"Welcome to {name}{', ' + display_name if display_name else ''}!\n\n"
        f"Your account has been created. Sign in at: {login_url or settings.FRONTEND_URL}"
    )
    return await send_email(to_email, subject, html_body, text_body)
