"""Signed QR Attendance token generation, verification, and inline SVG rendering."""
import io
import secrets
from datetime import timedelta

import qrcode
import qrcode.image.svg
from django.core.signing import BadSignature, SignatureExpired, TimestampSigner
from django.utils import timezone

from apps.attendance.models import AttendanceSession

QR_SIGNER_SALT = "campus360-qr-attendance"


def generate_qr_session_token(session: AttendanceSession, *, expiry_minutes: int = 5) -> tuple[str, object]:
    """Generate a short-lived HMAC-signed token for an AttendanceSession."""
    clamped_minutes = max(1, min(60, int(expiry_minutes)))
    signer = TimestampSigner(salt=QR_SIGNER_SALT)
    nonce = secrets.token_urlsafe(8)
    raw_value = f"{session.pk}:{nonce}"
    signed_token = signer.sign(raw_value)
    expires_at = timezone.now() + timedelta(minutes=clamped_minutes)
    return signed_token, expires_at


def verify_qr_session_token(token: str) -> tuple[AttendanceSession | None, str | None]:
    """Verify signed QR token, active session status, and expiry window.

    Returns (session, error_message).
    """
    token = (token or "").strip()
    if not token:
        return None, "QR attendance token is missing."

    signer = TimestampSigner(salt=QR_SIGNER_SALT)
    try:
        # Allow up to 60 minutes max signature age; exact window enforced by qr_expires_at
        unsigned = signer.unsign(token, max_age=3600)
    except SignatureExpired:
        return None, "This QR attendance token has expired."
    except BadSignature:
        return None, "Invalid or tampered QR attendance token."

    session_id = unsigned.split(":", 1)[0]
    session = (
        AttendanceSession.objects.select_related("section", "subject", "department", "faculty__user")
        .filter(pk=session_id)
        .first()
    )
    if session is None:
        return None, "Attendance session could not be found."
    if not session.qr_is_active or session.qr_token != token:
        return None, "This QR attendance session is no longer active."
    if session.is_finalized:
        return None, "This attendance session has already been finalized by faculty."
    if session.qr_expires_at and timezone.now() > session.qr_expires_at:
        return None, "This QR attendance session has expired. Ask your faculty to mark attendance manually."
    return session, None


def render_qr_svg(payload_text: str) -> str:
    """Render a crisp inline SVG QR code without external network calls."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(payload_text)
    qr.make(fit=True)
    img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode("utf-8")
