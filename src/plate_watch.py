"""Plate watch — alert a user when a specific vehicle's registry data changes.

One row per (user, plate) with a JSON snapshot of the fields that matter when
buying/following a car: ownership, test expiry, km, colour, inactive/scrapped
status, recalls, personal import, disability tag. A daily job re-fetches each
watched plate once (shared across watchers), diffs it against the snapshot and
DMs the watchers whose snapshot changed. Entitlement (Premium) is checked by
the callers (bot callback / API), not here.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Awaitable, Callable, Optional

from src.db import execute

logger = logging.getLogger(__name__)

MAX_PLATE_WATCHES = 10
_COLS = "id, user_id, plate, label, snapshot, active, created_at, last_checked"


async def init_plate_watch() -> None:
    await execute("""CREATE TABLE IF NOT EXISTS plate_watches (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    plate        TEXT NOT NULL,
    label        TEXT NOT NULL DEFAULT '',
    snapshot     TEXT NOT NULL DEFAULT '{}',
    active       INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    last_checked TEXT,
    UNIQUE(user_id, plate)
)""")
    await execute("CREATE INDEX IF NOT EXISTS idx_pw_plate ON plate_watches(plate) WHERE active=1")
    await execute("CREATE INDEX IF NOT EXISTS idx_pw_user ON plate_watches(user_id)")


def _s(v) -> str:
    return str(v).strip() if v is not None else ""


def snapshot_of(record: dict) -> dict:
    """The change-worthy slice of a registry record (JSON-serialisable, stable types)."""
    ownership = record.get("_ownership") or []
    last_owner = ownership[-1] if ownership else {}
    recalls = record.get("_recalls") or []
    try:
        km = int(float(record.get("kilometer_test_aharon")))
    except (TypeError, ValueError):
        km = None
    return {
        "owners": len(ownership) or None,
        "last_owner_dt": _s(last_owner.get("baalut_dt"))[:10],
        "last_owner_type": _s(last_owner.get("baalut")),
        "baalut": _s(record.get("baalut")),
        "tokef_dt": _s(record.get("tokef_dt"))[:10],
        "mivchan_dt": _s(record.get("mivchan_acharon_dt"))[:10],
        "km": km,
        "color": _s(record.get("tzeva_rechev")),
        "inactive": bool(record.get("_inactive_registry") or record.get("_inactive_no_degem")),
        "scrapped_dt": _s(record.get("_scrapped_dt"))[:10],
        "recalls": len(recalls) if record.get("_recalls_by_plate") else None,
        "personal_import": bool(record.get("_personal_import")),
        "tag_nache": bool(record.get("_tag_nache")),
    }


def _fmt_date(iso: str) -> str:
    parts = (iso or "")[:10].split("-")
    return f"{parts[2]}/{parts[1]}/{parts[0]}" if len(parts) == 3 else (iso or "—")


def diff_snapshots(old: dict, new: dict) -> list[str]:
    """Hebrew change lines; empty when nothing meaningful changed.

    A field that was unknown (None/'') in the old snapshot and is known now is
    NOT a change — it usually means the earlier fetch was partial.
    """
    lines: list[str] = []

    def known(v) -> bool:
        return v is not None and v != ""

    if known(old.get("owners")) and known(new.get("owners")) and new["owners"] != old["owners"]:
        lines.append(f"👥 מספר הבעלויות השתנה: {old['owners']} ← {new['owners']}")
    elif (known(old.get("last_owner_dt")) and known(new.get("last_owner_dt"))
          and new["last_owner_dt"] != old["last_owner_dt"]):
        lines.append(f"👥 נרשמה בעלות חדשה בתאריך {_fmt_date(new['last_owner_dt'])}")
    if known(old.get("baalut")) and known(new.get("baalut")) and new["baalut"] != old["baalut"]:
        lines.append(f"🏷 סוג הבעלות השתנה: {old['baalut']} ← {new['baalut']}")
    if known(old.get("tokef_dt")) and known(new.get("tokef_dt")) and new["tokef_dt"] != old["tokef_dt"]:
        lines.append(f"📅 תוקף הטסט השתנה: {_fmt_date(old['tokef_dt'])} ← {_fmt_date(new['tokef_dt'])}")
    if known(old.get("km")) and known(new.get("km")) and new["km"] != old["km"]:
        if new["km"] < old["km"]:
            lines.append(f"🛣 הקילומטראז' הרשום ירד: {old['km']:,} ← {new['km']:,} ק\"מ — שווה בדיקה")
        else:
            lines.append(f"🛣 הקילומטראז' הרשום עודכן: {old['km']:,} ← {new['km']:,} ק\"מ")
    if known(old.get("color")) and known(new.get("color")) and new["color"] != old["color"]:
        lines.append(f"🎨 הצבע הרשום השתנה: {old['color']} ← {new['color']}")
    if not old.get("inactive") and new.get("inactive"):
        lines.append("⚠️ הרכב עבר למרשם לא פעיל")
    elif old.get("inactive") and not new.get("inactive"):
        lines.append("✅ הרכב חזר למרשם הפעיל")
    if not known(old.get("scrapped_dt")) and known(new.get("scrapped_dt")):
        lines.append(f"🛑 הרכב בוטל סופית (גרוטאה) בתאריך {_fmt_date(new['scrapped_dt'])}")
    if known(old.get("recalls")) and known(new.get("recalls")) and new["recalls"] > old["recalls"]:
        lines.append(f"🔧 נוסף ריקול פתוח לרכב ({old['recalls']} ← {new['recalls']})")
    if not old.get("personal_import") and new.get("personal_import"):
        lines.append("📦 הרכב סומן כיבוא אישי")
    if not old.get("tag_nache") and new.get("tag_nache"):
        lines.append("♿ נוסף תג נכה לרכב")
    elif old.get("tag_nache") and not new.get("tag_nache"):
        lines.append("♿ תג הנכה הוסר מהרכב")
    return lines


def label_for(record: dict) -> str:
    make = record.get("tozeret_nm") or ""
    model = record.get("kinuy_mishari") or record.get("degem_nm") or ""
    year = record.get("shnat_yitzur") or ""
    return " ".join(str(p) for p in (make, model, year) if p).strip()


def _row(r) -> dict:
    try:
        snap = json.loads(r[4] or "{}")
    except Exception:
        snap = {}
    return {"id": r[0], "user_id": r[1], "plate": r[2], "label": r[3], "snapshot": snap,
            "active": bool(r[5]), "created_at": r[6], "last_checked": r[7]}


async def add_watch(user_id: int, plate: str, record: dict) -> dict:
    """Create or re-arm a watch, refreshing the baseline snapshot. Returns the row."""
    await execute(
        "INSERT INTO plate_watches (user_id, plate, label, snapshot) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id, plate) DO UPDATE SET label=excluded.label, "
        "snapshot=excluded.snapshot, active=1",
        [user_id, plate, label_for(record), json.dumps(snapshot_of(record), ensure_ascii=False)],
    )
    return await get_watch(user_id, plate)


async def get_watch(user_id: int, plate: str) -> Optional[dict]:
    r = await execute(f"SELECT {_COLS} FROM plate_watches WHERE user_id=? AND plate=?", [user_id, plate])
    return _row(r.rows[0]) if r.rows else None


async def list_watches(user_id: int) -> list[dict]:
    r = await execute(
        f"SELECT {_COLS} FROM plate_watches WHERE user_id=? ORDER BY active DESC, created_at DESC",
        [user_id],
    )
    return [{k: v for k, v in _row(x).items() if k != "snapshot"} for x in r.rows]


async def count_active(user_id: int) -> int:
    r = await execute("SELECT COUNT(*) FROM plate_watches WHERE user_id=? AND active=1", [user_id])
    return int(r.rows[0][0])


async def stop_watch(watch_id: int, user_id: int) -> bool:
    r = await execute("SELECT 1 FROM plate_watches WHERE id=? AND user_id=?", [watch_id, user_id])
    if not r.rows:
        return False
    await execute("UPDATE plate_watches SET active=0 WHERE id=? AND user_id=?", [watch_id, user_id])
    return True


async def delete_watch(watch_id: int, user_id: int) -> bool:
    r = await execute("SELECT 1 FROM plate_watches WHERE id=? AND user_id=?", [watch_id, user_id])
    if not r.rows:
        return False
    await execute("DELETE FROM plate_watches WHERE id=? AND user_id=?", [watch_id, user_id])
    return True


async def _save_snapshot(watch_id: int, snap: dict) -> None:
    await execute(
        "UPDATE plate_watches SET snapshot=?, last_checked=datetime('now') WHERE id=?",
        [json.dumps(snap, ensure_ascii=False), watch_id],
    )


async def run_checks(
    send: Callable[[dict, list[str]], Awaitable[Optional[bool]]],
    fetch_record: Callable[[str], Awaitable[Optional[dict]]],
    max_plates: int = 300,
) -> int:
    """Daily check. `send(watch, change_lines)` -> True delivered, False temporary
    failure (snapshot kept, retried tomorrow), None permanent (user blocked -> stop).
    Each distinct plate is fetched once however many users watch it."""
    r = await execute(f"SELECT {_COLS} FROM plate_watches WHERE active=1")
    watches = [_row(x) for x in r.rows]
    by_plate: dict[str, list[dict]] = {}
    for w in watches:
        by_plate.setdefault(w["plate"], []).append(w)

    sent = 0
    sem = asyncio.Semaphore(3)

    async def check_plate(plate: str, group: list[dict]) -> None:
        nonlocal sent
        async with sem:
            try:
                record = await fetch_record(plate)
            except Exception as exc:
                logger.warning("plate watch fetch failed plate=%s: %s", plate, type(exc).__name__)
                return
        if not record:
            return  # registry hiccup / vehicle gone: keep snapshots, retry tomorrow
        new_snap = snapshot_of(record)
        for w in group:
            lines = diff_snapshots(w["snapshot"], new_snap)
            if not lines:
                await _save_snapshot(w["id"], new_snap)   # refresh baseline silently
                continue
            # Claim the new baseline before sending (no double-send after a crash);
            # a temporary send failure restores the old one so tomorrow retries.
            await _save_snapshot(w["id"], new_snap)
            try:
                ok = await send(w, lines)
            except Exception as exc:
                logger.warning("plate watch send failed id=%s: %s", w["id"], type(exc).__name__)
                ok = False
            if ok:
                sent += 1
            elif ok is None:
                await execute("UPDATE plate_watches SET active=0 WHERE id=?", [w["id"]])
            else:
                await _save_snapshot(w["id"], w["snapshot"])

    plates = list(by_plate.items())[:max_plates]
    await asyncio.gather(*(check_plate(p, g) for p, g in plates), return_exceptions=True)
    return sent
