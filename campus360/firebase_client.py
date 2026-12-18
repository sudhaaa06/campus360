"""Lazy, credential-safe Cloud Firestore integration for Campus360."""
from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Any

from django.conf import settings

logger = logging.getLogger(__name__)


def _apply_env_defaults() -> None:
    """Propagate Django Firebase environment settings for Google/Firebase SDKs without printing secrets."""
    creds_path = getattr(settings, "FIREBASE_CREDENTIALS_PATH", "")
    if creds_path and not os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = creds_path
    emulator_host = getattr(settings, "FIRESTORE_EMULATOR_HOST", "")
    if emulator_host and not os.environ.get("FIRESTORE_EMULATOR_HOST"):
        os.environ["FIRESTORE_EMULATOR_HOST"] = emulator_host


def get_firebase_status() -> dict[str, Any]:
    """Return non-sensitive Firebase integration readiness status for diagnostics and system settings."""
    project_id = getattr(settings, "FIREBASE_PROJECT_ID", "")
    database_id = getattr(settings, "FIREBASE_DATABASE_ID", "(default)")
    creds_path = getattr(settings, "FIREBASE_CREDENTIALS_PATH", "")
    emulator_host = getattr(settings, "FIRESTORE_EMULATOR_HOST", "")
    web_cfg = getattr(settings, "FIREBASE_WEB_CONFIG", {})

    sdk_installed = False
    try:
        from google.cloud import firestore  # noqa: F401
        sdk_installed = True
    except ImportError:
        try:
            import firebase_admin  # noqa: F401
            sdk_installed = True
        except ImportError:
            sdk_installed = False

    return {
        "enabled": bool(getattr(settings, "FIREBASE_ENABLED", False)),
        "project_id": project_id,
        "database_id": database_id,
        "web_configured": bool(web_cfg.get("apiKey") and web_cfg.get("appId") and project_id),
        "credentials_configured": bool(creds_path or emulator_host),
        "emulator_host": emulator_host,
        "sdk_installed": sdk_installed,
    }


@lru_cache(maxsize=1)
def get_firestore_client():
    """Return a cached Firestore client when Firebase is enabled and configured, or None safely."""
    if not getattr(settings, "FIREBASE_ENABLED", False):
        return None
    project_id = getattr(settings, "FIREBASE_PROJECT_ID", "")
    if not project_id:
        logger.warning("FIREBASE_ENABLED is True but FIREBASE_PROJECT_ID is empty.")
        return None

    _apply_env_defaults()
    database_id = getattr(settings, "FIREBASE_DATABASE_ID", "(default)") or "(default)"

    try:
        from google.cloud import firestore

        return firestore.Client(project=project_id, database=database_id)
    except Exception as exc:
        logger.warning("Cloud Firestore client unavailable (%s); continuing with local database only.", exc)
        return None


def sync_announcement_to_firestore(announcement) -> bool:
    """Mirror an institutional announcement to Firestore `announcements/{id}` safely."""
    db = get_firestore_client()
    if db is None:
        return False
    try:
        payload = {
            "id": str(announcement.pk),
            "title": str(getattr(announcement, "title", "")),
            "body": str(getattr(announcement, "content", getattr(announcement, "body", ""))),
            "category": str(getattr(announcement, "category", "GENERAL")),
            "target_role": str(getattr(announcement, "target_role", "ALL") or "ALL"),
            "is_active": bool(getattr(announcement, "is_published", getattr(announcement, "is_active", True))),
            "published_at": announcement.created_at.isoformat() if getattr(announcement, "created_at", None) else "",
        }
        db.collection("announcements").document(str(announcement.pk)).set(payload, merge=True)
        return True
    except Exception as exc:
        logger.warning("Failed syncing announcement %s to Firestore: %s", getattr(announcement, "pk", ""), exc)
        return False


def sync_notification_to_firestore(notification) -> bool:
    """Mirror a user notification to Firestore `notifications_feed/{user_id}/items/{id}` safely."""
    db = get_firestore_client()
    if db is None:
        return False
    try:
        recipient_id = str(getattr(notification, "recipient_id", ""))
        if not recipient_id:
            return False
        payload = {
            "id": str(notification.pk),
            "title": str(getattr(notification, "title", "")),
            "message": str(getattr(notification, "message", "")),
            "event_type": str(getattr(notification, "event_type", "")),
            "is_read": bool(getattr(notification, "is_read", False)),
            "created_at": notification.created_at.isoformat() if getattr(notification, "created_at", None) else "",
        }
        (
            db.collection("notifications_feed")
            .document(recipient_id)
            .collection("items")
            .document(str(notification.pk))
            .set(payload, merge=True)
        )
        return True
    except Exception as exc:
        logger.warning("Failed syncing notification %s to Firestore: %s", getattr(notification, "pk", ""), exc)
        return False


def verify_firebase_id_token(id_token: str) -> dict[str, Any]:
    """Verify a client-supplied Firebase Auth ID token using Google public X.509 certificates."""
    if not id_token or not isinstance(id_token, str):
        raise ValueError("Missing Firebase ID token.")
    project_id = getattr(settings, "FIREBASE_PROJECT_ID", "").strip()
    if not project_id:
        raise RuntimeError("FIREBASE_PROJECT_ID is not configured.")

    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token as google_id_token

    claims = google_id_token.verify_firebase_token(
        id_token,
        google_requests.Request(),
        audience=project_id,
        clock_skew_in_seconds=120,
    )
    expected_issuer = f"https://securetoken.google.com/{project_id}"
    if claims.get("iss") != expected_issuer or not claims.get("sub"):
        raise ValueError("Invalid Firebase token issuer or subject.")
    return claims


def fetch_google_userinfo(access_token: str) -> dict[str, Any]:
    """Fetch verified Google profile/email from Google OIDC UserInfo when omitted from Firebase claims."""
    if not access_token or not isinstance(access_token, str):
        return {}
    import json
    import urllib.request

    req = urllib.request.Request(
        "https://openidconnect.googleapis.com/v1/userinfo",
        headers={"Authorization": f"Bearer {access_token.strip()}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        logger.warning("Unable to fetch Google userinfo fallback (%s)", type(exc).__name__)
        return {}
