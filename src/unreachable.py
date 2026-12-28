"""Users Telegram says we cannot reach (blocked the bot / deleted account).

Broadcast send failures used to be swallowed as a bare count, so there was no
way to know *who* failed or why. Every permanent delivery failure is now
recorded here with its reason, and the admin can probe all users quietly
(sendChatAction — no message is delivered) and delete confirmed-unreachable
accounts.
"""
from __future__ import annotations

# Telegram error substrings that mean "this user will never receive a message"
# (as opposed to transient network/rate-limit failures, which are not recorded).
_PERMANENT = (
    ("bot was blocked", "blocked_bot"),
    ("bot can't initiate conversation", "never_started"),
    ("bot can’t initiate conversation", "never_started"),
    ("chat not found", "chat_not_found"),
    ("user is deactivated", "deactivated"),
    ("peer_id_invalid", "chat_not_found"),
)

REASON_HE = {
    "blocked_bot": "חסם את הבוט",
    "never_started": "טרם הפעיל את הבוט",
    "chat_not_found": "הצ׳אט לא קיים (חשבון נמחק?)",
    "deactivated": "חשבון מושבת/מחוק",
}


def classify_error(exc: BaseException) -> str | None:
    """Permanent-unreachable reason for a Telegram send error, else None."""
    text = str(exc).lower()
    for needle, reason in _PERMANENT:
        if needle in text:
            return reason
    return None


async def init_unreachable() -> None:
    from src.db import execute
    await execute(
        "CREATE TABLE IF NOT EXISTS unreachable_users ("
        " user_id INTEGER PRIMARY KEY,"
        " reason TEXT DEFAULT '',"
        " fail_count INTEGER DEFAULT 1,"
        " first_seen TEXT DEFAULT (datetime('now')),"
        " last_seen TEXT DEFAULT (datetime('now')))"
    )


async def record_unreachable(user_id: int, reason: str) -> None:
    from src.db import execute
    try:
        await execute(
            "INSERT INTO unreachable_users (user_id, reason) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET reason=excluded.reason, "
            "fail_count=fail_count+1, last_seen=datetime('now')",
            [int(user_id), reason],
        )
    except Exception:
        pass


async def clear_unreachable(user_id: int) -> None:
    """User proved reachable again (successful send / probe)."""
    from src.db import execute
    try:
        await execute("DELETE FROM unreachable_users WHERE user_id=?", [int(user_id)])
    except Exception:
        pass


async def list_unreachable() -> list[dict]:
    from src.db import execute
    r = await execute(
        "SELECT u.user_id, u.username, u.full_name, u.last_seen, u.searches_quota, "
        "u.quota_expires, x.reason, x.fail_count, x.first_seen, x.last_seen "
        "FROM unreachable_users x JOIN users u ON u.user_id = x.user_id "
        "ORDER BY x.last_seen DESC"
    )
    return [
        {
            "user_id": row[0], "username": row[1] or "", "full_name": row[2] or "",
            "user_last_seen": row[3], "searches_quota": row[4],
            "quota_expires": row[5], "reason": row[6],
            "reason_he": REASON_HE.get(row[6], row[6]),
            "fail_count": row[7], "first_seen": row[8], "last_seen": row[9],
        }
        for row in r.rows
    ]
