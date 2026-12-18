"""Server-side Gemini API integration (Interactions API), PII minimization, timeouts, and rate limiting."""
import logging
import re
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)


class AIRateLimitExceeded(Exception):
    """Raised when a user exceeds their per-minute AI request quota."""

    def __init__(self, retry_after_seconds: int = 60):
        self.retry_after_seconds = retry_after_seconds
        super().__init__(f"AI assistant rate limit reached. Please wait {retry_after_seconds} seconds.")


def is_gemini_configured() -> bool:
    """Return True only when a non-empty server-side GEMINI_API_KEY is present."""
    return bool(getattr(settings, "GEMINI_API_KEY", "").strip())


def check_and_consume_rate_limit(user) -> tuple[int, int]:
    """Enforce per-user sliding-minute request limit using Django's cache.

    Returns (remaining_requests, limit). Raises AIRateLimitExceeded when exhausted.
    """
    limit = max(1, int(getattr(settings, "AI_RATE_LIMIT_PER_MINUTE", 20)))
    now = timezone.now()
    bucket = now.strftime("%Y%m%d%H%M")
    cache_key = f"campus360:ai_rl:{user.pk}:{bucket}"
    current = cache.get(cache_key)
    if current is None:
        cache.set(cache_key, 1, timeout=65)
        return max(0, limit - 1), limit
    current_int = int(current)
    if current_int >= limit:
        retry_after = max(5, 60 - now.second)
        raise AIRateLimitExceeded(retry_after_seconds=retry_after)
    cache.set(cache_key, current_int + 1, timeout=65)
    return max(0, limit - (current_int + 1)), limit


def sanitize_pii_for_llm(text: str, user=None) -> str:
    """Strip personal identifiers (emails, phones, IDs, full name) before sending context to external AI."""
    cleaned = text or ""
    cleaned = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[REDACTED_EMAIL]", cleaned)
    cleaned = re.sub(r"\b(?:\+?\d[\d\s-]{7,}\d)\b", "[REDACTED_PHONE]", cleaned)
    if user is not None:
        full_name = (getattr(user, "full_name", "") or "").strip()
        if len(full_name) >= 3:
            cleaned = re.sub(re.escape(full_name), "the student", cleaned, flags=re.IGNORECASE)
        email = (getattr(user, "email", "") or "").strip()
        if email:
            cleaned = cleaned.replace(email, "[REDACTED_EMAIL]")
    return cleaned


def _call_gemini_interactions(api_key: str, model_name: str, system_instruction: str, user_prompt: str) -> str:
    """Execute a stateless Interactions API turn via the official google-genai SDK."""
    from google import genai

    client = genai.Client(api_key=api_key)
    interaction = client.interactions.create(
        model=model_name,
        input=user_prompt,
        system_instruction=system_instruction,
        store=False,
    )
    text = getattr(interaction, "output_text", None)
    if text:
        return str(text).strip()
    outputs = getattr(interaction, "outputs", None) or []
    parts = []
    for item in outputs:
        val = getattr(item, "text", None)
        if val:
            parts.append(str(val))
    return "\n".join(parts).strip()


def generate_gemini_reply(
    *,
    system_instruction: str,
    user_prompt: str,
    user=None,
    timeout_seconds: float | None = None,
) -> tuple[str | None, str | None]:
    """Safely invoke Gemini through the Django backend with timeout & fallback error codes.

    Returns (reply_text, error_code) where error_code is None on success, or one of:
    'not_configured', 'timeout', 'api_error', 'empty_response'.
    """
    api_key = getattr(settings, "GEMINI_API_KEY", "").strip()
    if not api_key:
        return None, "not_configured"

    model_name = getattr(settings, "GEMINI_MODEL", "gemini-4-hydrogen")
    timeout = float(timeout_seconds or getattr(settings, "GEMINI_TIMEOUT_SECONDS", 15))
    safe_prompt = sanitize_pii_for_llm(user_prompt, user=user)
    safe_sys = sanitize_pii_for_llm(system_instruction, user=user)

    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(_call_gemini_interactions, api_key, model_name, safe_sys, safe_prompt)
    try:
        result = future.result(timeout=timeout)
        if not result:
            return None, "empty_response"
        return result, None
    except FuturesTimeoutError:
        future.cancel()
        logger.warning("Gemini API call timed out after %.1fs", timeout)
        return None, "timeout"
    except Exception as exc:
        logger.warning("Gemini API fallback triggered (%s)", type(exc).__name__)
        return None, "api_error"
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
