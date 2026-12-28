"""Admin error alerts — throttled, secret-safe summaries of unhandled errors.

Both surfaces (Telegram bot handlers, FastAPI) funnel unexpected exceptions
here; the admin gets at most one DM per error signature per hour, so a broken
dependency cannot flood the chat. The text is built from the exception type
and a sanitised message only — never a raw traceback (which can carry tokens
in URLs/headers).
"""
from __future__ import annotations

import re
import time
from typing import Optional

_WINDOW_SECONDS = 3600
_last_sent: dict[str, float] = {}

_SECRET_PATTERNS = (
    (re.compile(r"(?i)(token|secret|api[_-]?key|authorization|password)([=:\s]+)\S+"), r"\1\2<redacted>"),
    (re.compile(r"bot\d{6,}:[A-Za-z0-9_-]{20,}"), "bot<redacted>"),          # Telegram bot token
    (re.compile(r"[A-Za-z0-9_-]{32,}"), "<redacted>"),                        # long opaque strings
)


def sanitize(text: str, limit: int = 300) -> str:
    out = str(text or "")
    for pattern, repl in _SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    return out[:limit]


def should_alert(signature: str, now: Optional[float] = None) -> bool:
    """True (and records the send) at most once per signature per hour."""
    now = time.monotonic() if now is None else now
    last = _last_sent.get(signature)
    if last is not None and now - last < _WINDOW_SECONDS:
        return False
    _last_sent[signature] = now
    if len(_last_sent) > 500:   # bound memory; oldest signatures simply re-alert sooner
        for key in sorted(_last_sent, key=_last_sent.get)[:250]:
            _last_sent.pop(key, None)
    return True


def format_alert(source: str, exc: BaseException) -> Optional[str]:
    """HTML alert text for the admin DM, or None when throttled."""
    signature = f"{source}:{type(exc).__name__}:{sanitize(str(exc), 80)}"
    if not should_alert(signature):
        return None
    import html
    return (
        "🚨 <b>שגיאה לא מטופלת</b>\n"
        f"מקור: {html.escape(source)}\n"
        f"סוג: <code>{html.escape(type(exc).__name__)}</code>\n"
        f"{html.escape(sanitize(str(exc)))}"
    )
