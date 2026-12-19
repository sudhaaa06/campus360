"""Lazy, credential-safe Cloud Firestore integration for Campus360."""
from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Any

from django.conf import settings

logger = logging.getLogger(__name__)

REQUIRED_FIREBASE_WEB_ENV_VARS = (
    ("FIREBASE_API_KEY", "apiKey"),
    ("FIREBASE_AUTH_DOMAIN", "authDomain"),
    ("FIREBASE_PROJECT_ID", "projectId"),
    ("FIREBASE_APP_ID", "appId"),
)


def _clean_cfg_value(value: Any) -> str:
    if value is None:
        return ""
    cleaned = str(value).strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {'"', "'"}:
        cleaned = cleaned[1:-1].strip()
    return cleaned


def get_firebase_web_config() -> dict[str, str] | None:
    """Return normalized Firebase Web SDK config when enabled and all 4 required values are present."""
    if not bool(getattr(settings, "FIREBASE_ENABLED", False)):
        return None
    raw_cfg = getattr(settings, "FIREBASE_WEB_CONFIG", {}) or {}
    project_id = _clean_cfg_value(raw_cfg.get("projectId") or getattr(settings, "FIREBASE_PROJECT_ID", ""))
    normalized = {
        "apiKey": _clean_cfg_value(raw_cfg.get("apiKey")),
        "authDomain": _clean_cfg_value(raw_cfg.get("authDomain")),
        "projectId": project_id,
        "storageBucket": _clean_cfg_value(raw_cfg.get("storageBucket")),
        "messagingSenderId": _clean_cfg_value(raw_cfg.get("messagingSenderId")),
        "appId": _clean_cfg_value(raw_cfg.get("appId")),
    }
    if all(normalized.get(config_key) for _, config_key in REQUIRED_FIREBASE_WEB_ENV_VARS):
        return normalized
    return None


def validate_firebase_config(*, log_warnings: bool = False) -> dict[str, Any]:
    """Validate Firebase/Google Sign-In readiness using safe variable-name diagnostics only."""
    enabled = bool(getattr(settings, "FIREBASE_ENABLED", False))
    raw_cfg = getattr(settings, "FIREBASE_WEB_CONFIG", {}) or {}
    project_id = _clean_cfg_value(raw_cfg.get("projectId") or getattr(settings, "FIREBASE_PROJECT_ID", ""))

    missing_web_variables = []
    for env_name, cfg_key in REQUIRED_FIREBASE_WEB_ENV_VARS:
        val = project_id if cfg_key == "projectId" else _clean_cfg_value(raw_cfg.get(cfg_key))
        if not val:
            missing_web_variables.append(env_name)

    missing_variables = list(missing_web_variables)
    if not enabled:
        missing_variables.insert(0, "FIREBASE_ENABLED")

    web_configured = len(missing_web_variables) == 0
    google_signin_enabled = enabled and web_configured

    if log_warnings:
        if enabled and missing_web_variables:
            logger.warning(
                "Firebase is enabled but Google Sign-In web config is incomplete; missing environment variables: %s",
                ", ".join(missing_web_variables),
            )
        elif not enabled and not getattr(settings, "DEBUG", False):
            logger.info(
                "Firebase Google Sign-In is disabled in this environment (FIREBASE_ENABLED=False%s).",
                f"; missing keys: {', '.join(missing_web_variables)}" if missing_web_variables else "",
            )
        if getattr(settings, "IS_VERCEL", False) and not _clean_cfg_value(getattr(settings, "DATABASE_URL", "")):
            logger.warning(
                "Vercel deployment is running without DATABASE_URL; configure a persistent PostgreSQL DATABASE_URL for production users and sessions."
            )

    return {
        "enabled": enabled,
        "web_configured": web_configured,
        "google_signin_enabled": google_signin_enabled,
        "missing_web_variables": missing_web_variables,
        "missing_variables": missing_variables,
    }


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
    project_id = _clean_cfg_value(getattr(settings, "FIREBASE_PROJECT_ID", ""))
    database_id = _clean_cfg_value(getattr(settings, "FIREBASE_DATABASE_ID", "(default)")) or "(default)"
    creds_path = _clean_cfg_value(getattr(settings, "FIREBASE_CREDENTIALS_PATH", ""))
    emulator_host = _clean_cfg_value(getattr(settings, "FIRESTORE_EMULATOR_HOST", ""))
    validation = validate_firebase_config(log_warnings=False)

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
        "enabled": validation["enabled"],
        "project_id": project_id,
        "database_id": database_id,
        "web_configured": validation["web_configured"],
        "google_signin_enabled": validation["google_signin_enabled"],
        "missing_variables": validation["missing_variables"],
        "missing_web_variables": validation["missing_web_variables"],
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
    project_id = _clean_cfg_value(getattr(settings, "FIREBASE_PROJECT_ID", ""))
    if not project_id:
        raise RuntimeError("FIREBASE_PROJECT_ID is not configured.")

    import time
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token as google_id_token

    claims = google_id_token.verify_firebase_token(
        id_token,
        google_requests.Request(),
        audience=project_id,
        clock_skew_in_seconds=120,
    )
    if claims.get("aud") and claims.get("aud") != project_id:
        raise ValueError("Invalid Firebase token audience.")
    expected_issuer = f"https://securetoken.google.com/{project_id}"
    if claims.get("iss") != expected_issuer or not claims.get("sub"):
        raise ValueError("Invalid Firebase token issuer or subject.")
    exp = claims.get("exp")
    if exp is not None and float(exp) + 120 < time.time():
        raise ValueError("Firebase authentication token has expired.")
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
