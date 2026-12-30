"""
All user-facing bot copy lives here.

Every builder returns Telegram **HTML** (ParseMode.HTML) and addresses the user
by first name in a friendly, conversational tone. Dynamic values are always
passed through ``esc()`` so user-controlled text can never break the markup.

Supported tags: <b> <i> <u> <code> <pre> <a href> <blockquote>.
"""

from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Optional

DEFAULT_NAME = "חבר"


# ─────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────

def esc(value) -> str:
    """HTML-escape any value for safe use inside a Telegram HTML message."""
    return html.escape(str(value if value is not None else ""), quote=False)


def attr(value) -> str:
    """Escape a value for use inside an HTML attribute (e.g. href)."""
    return html.escape(str(value or ""), quote=True)


def b(value) -> str:
    return f"<b>{esc(value)}</b>"


def i(value) -> str:
    return f"<i>{esc(value)}</i>"


def code(value) -> str:
    return f"<code>{esc(value)}</code>"


def link(text: str, url: str) -> str:
    return f'<a href="{attr(url)}">{esc(text)}</a>'


def quote(inner_html: str) -> str:
    """Wrap already-escaped HTML in a blockquote."""
    return f"<blockquote>{inner_html}</blockquote>"


def first_name(full_name: str = "", username: str = "") -> str:
    """First name for greetings. Never raises; falls back to a neutral word."""
    for candidate in (full_name or "").split():
        token = candidate.strip()
        if any(ch.isalpha() for ch in token):
            return token[:20]
    return DEFAULT_NAME


def strip_html(text: str) -> str:
    """Plain-text version of a message, used for the sent-messages log."""
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def _n(name: str) -> str:
    """Bold, escaped first name."""
    return b(name or DEFAULT_NAME)


def _count(n: int, one: str, many: str) -> str:
    return one if n == 1 else f"{n} {many}"


def fmt_expiry(raw: str) -> str:
    """Subscription expiry (stored as naive UTC) shown as an Israel-time date."""
    try:
        from src.tz import utc_to_il
        return utc_to_il(raw).strftime("%d/%m/%Y")
    except Exception:
        return fmt_date(raw)


def fmt_date(raw: str) -> str:
    try:
        return datetime.fromisoformat(str(raw)[:10]).strftime("%d/%m/%Y")
    except Exception:
        return str(raw)[:10]


# ─────────────────────────────────────────────
# Account status
# ─────────────────────────────────────────────

def quota_line(left: int, expires: Optional[str] = None) -> str:
    """One-line account status. left: -1 = live subscription, anything else = free plan."""
    if left == -1:
        if expires:
            return f"⭐ מסלול Premium פעיל עד {b(fmt_expiry(expires))}"
        return "⭐ יש לך מסלול Premium קבוע"
    return "🆓 אתה במסלול החינמי — אם תרצה את פיצ'רי הפרימיום, אפשר להצטרף למנוי בכל רגע"


def welcome(name: str, status_html: str, is_new: bool = False) -> str:
    opener = (
        f"👋 היי {_n(name)}, איזה כיף שהצטרפת ל-{b('CarInfo')}!"
        if is_new else
        f"👋 היי {_n(name)}, טוב לראות אותך שוב ב-{b('CarInfo')}!"
    )
    return (
        f"{opener}\n"
        f"{i('הבוט החכם לבדיקת רכבים בישראל 🇮🇱')}\n\n"
        "שלח לי מספר רכב, ותוך כמה שניות אכין לך:\n\n"
        "📋 פרטי הרכב המלאים\n"
        "👥 היסטוריית בעלויות\n"
        "⚙️ מפרט טכני מלא\n"
        "🛡️ בטיחות ו-ADAS\n"
        "🔔 ריקולים פתוחים\n"
        "💰 הערכת מחיר שוק\n\n"
        + quote(f"🔍 {b('איך מתחילים?')}\nפשוט שולחים לי מספר רכב, למשל: {code('1234567')}\nיש לך מספר שלדה (VIN) בן 17 תווים? גם זה עובד.")
        + f"\n\n{status_html}"
    )


CONSENT_ITEMS = [
    "קראתי ואני מאשר/ת את תנאי השימוש ואת מדיניות הפרטיות",
    "אני מאשר/ת קבלת הודעות מהשירות — עדכונים, תזכורות והודעות שידור",
    "אני מבין/ה שהמידע מוצג כפי שהוא (AS-IS) ואינו ייעוץ מקצועי",
    "אני בן/בת 18 ומעלה",
]


def consent_screen(name: str, reapprove: bool = False) -> str:
    opener = (
        f"👋 היי {_n(name)}, עדכנו את תנאי השימוש ומדיניות הפרטיות, אז צריך אישור מחדש כדי להמשיך."
        if reapprove else
        f"👋 היי {_n(name)}, ברוך הבא ל-{b('CarInfo')}! שמח שאתה כאן."
    )
    checks = "\n".join(f"• {t}" for t in CONSENT_ITEMS)
    return (
        f"{opener}\n\n"
        f"{b('לפני שמתחילים, כמה דברים שחשוב שתדע:')}\n"
        + quote(
            "• פעולות בשירות עשויות להיות מתועדות בקבוצת ניהול פנימית לצורכי תמיכה ואבטחה.\n"
            "• מידע הרכב מגיע ממאגרים ציבוריים ועשוי להיות לא מעודכן או שגוי.\n"
            "• זכויותיך: עיון, תיקון ומחיקה מלאה של החשבון בכל עת "
            "(אפליקציה ← פרופיל ← מחיקת החשבון).\n"
            "• אפשר להפסיק לקבל שידורים בכל עת עם /optout."
        )
        + f"\n\n{b('בלחיצה על “אני מאשר/ת” אני מצהיר/ה כי:')}\n{checks}"
    )


def consent_required(name: str) -> str:
    return (
        f"👋 היי {_n(name)}, עוד לא יצא לנו להכיר 🙂\n\n"
        f"שלח {code('/start')}, אשר את התנאים, ונתחיל."
    )


def status(name: str, left: int, expires: Optional[str] = None) -> str:
    return f"📊 {_n(name)}, ככה נראה החשבון שלך כרגע:\n\n{quota_line(left, expires)}"


def help_text(name: str) -> str:
    return (
        f"📖 {_n(name)}, הנה הסבר קצר איך עובדים איתי:\n\n"
        "שלח לי מספר רכב (או מספר שלדה VIN), ואחזיר לך סיכום מהיר עם אפשרות לדוח המלא.\n\n"
        f"{b('מה יש בדוח?')}\n"
        "📋 פרטים כלליים · ⚙️ מפרט טכני\n"
        "🔧 גלגלים · 🛋️ ציוד\n"
        "🛡️ בטיחות · 🤖 ADAS\n"
        "📅 היסטוריה · 👥 בעלויות · 🔔 ריקולים\n\n"
        f"{b('פקודות שיכולות לעזור:')}\n"
        f"{code('/status')} — מצב החשבון שלך\n"
        f"{code('/buy')} — מסלול Premium\n"
        f"{code('/compare 1234567 7654321')} — השוואה בין שני רכבים\n"
        f"{code('/code XXXXXXXX')} — הפעלת קוד הטבה\n\n"
        + quote("נתקעת במשהו? אני כאן 🙂 אפשר גם לפתוח פנייה לתמיכה מהתפריט, ונחזור אליך.")
    )


def how_it_works(name: str, free: int, packages_html: str) -> str:
    return (
        f"ℹ️ {_n(name)}, בוא אסביר איך זה עובד:\n"
        f"{i('הבוט החכם לבדיקת רכבים בישראל')}\n\n"
        f"⚡ {b('שולחים לי מספר רכב — ומקבלים דוח מלא תוך שניות')}\n\n"
        f"📋 {b('מה אני בודק על כל רכב:')}\n"
        "🚗 פרטים כלליים – יצרן, דגם, שנה, צבע\n"
        "⚙️ מפרט טכני – מנוע, הנעה, דלק, כוח סוס\n"
        "🛞 גלגלים וצמיגים\n"
        "🪑 ציוד ונוחות – מיזוג, הגה כוח, חלונות\n"
        "🛡️ בטיחות – ABS, ESP, כריות אוויר, CO2\n"
        "🤖 מערכות ADAS – בלימה אוטומטית, שמירת נתיב\n"
        "📅 היסטוריה – רישום, טסט, ק\"מ, שינויי מבנה\n"
        "👥 בעלויות – כמה בעלים, פרטי/סוחר\n"
        "💰 הערכת מחיר שוק – על בסיס Yad2\n"
        "⚠️ ריקולים – תקלות ידועות של הדגם\n\n"
        f"🆓 {b('חינם:')} כל משתמש חדש מקבל {b(f'{free} ימי Premium')} לניסיון\n\n"
        f"🎁 {b('רוצה ימי Premium במתנה?')}\n"
        "ספר לחברים על הבוט, ועל כל חבר שמצטרף דרכך תקבל ימי Premium במתנה\n\n"
        f"⭐ {b('מסלולי מנוי:')}\n{packages_html}\n\n"
        + quote(
            f"🔑 יש קוד גישה? שלח {code('/code XXXXXXXX')}\n"
            "🎫 צריך עזרה? כפתור התמיכה בתפריט מחכה לך"
        )
    )


# ─────────────────────────────────────────────
# Access: payment wall, block, promo codes
# ─────────────────────────────────────────────

def payment_required(name: str, custom_text: Optional[str] = None) -> str:
    if custom_text:
        # Admin-authored plain text: escaped, with a personal opener.
        return f"🔒 {_n(name)}\n\n{esc(custom_text)}"
    return (
        f"🔒 {b(f'{name or DEFAULT_NAME}, הבדיקות החינמיות שלך נגמרו')}\n\n"
        "רוצה להמשיך לחפש רכבים? אפשר לבחור חבילה בכפתור למטה 👇\n\n"
        + quote("יש לך קוד הטבה? מעולה — אפשר להפעיל אותו גם מכאן 🎟️")
    )


def blocked(name: str) -> str:
    return (
        f"🚫 {_n(name)}, לצערי הגישה שלך לבוט חסומה כרגע.\n\n"
        "אם לדעתך זו טעות, אפשר לדבר עם המנהל דרך הכפתור למטה ונבדוק."
    )


def unblocked(name: str) -> str:
    return (
        f"✅ חדשות טובות, {_n(name)}!\n"
        "החסימה הוסרה — אפשר לחזור לחפש רכבים 🚗"
    )


def enter_code_prompt(name: str) -> str:
    return (
        f"🎟️ {_n(name)}, שלח לי את קוד ההטבה שלך ואפעיל אותו מיד\n"
        f"{i('(לא משנה אם באותיות קטנות או גדולות)')}"
    )


def code_usage() -> str:
    return f"🎟️ כדי להפעיל קוד, שלח לי ככה: {code('/code XXXXXXXX')}"


def code_applied(name: str, result: str) -> str:
    return (
        f"🎉 יש! {_n(name)}, הקוד הופעל\n\n"
        f"✅ {b(result)}\n\n"
        "יאללה, אפשר להתחיל לחפש רכבים 🚗"
    )


def code_rejected(name: str, reason: str) -> str:
    return (
        f"😕 {_n(name)}, הקוד לא עבד הפעם\n\n"
        f"{esc(reason)}\n\n"
        "בדוק שלא נפלה טעות בהקלדה ונסה שוב — או עבור לתפריט החבילות."
    )


def search_cancelled() -> str:
    return "אין בעיה, ביטלתי את החיפוש 👌"


# ─────────────────────────────────────────────
# Levi Yitzhak login
# ─────────────────────────────────────────────

def levi_phone_prompt(name: str) -> str:
    return (
        f"📗 {_n(name)}, בוא נתחבר למחירון {b('לוי יצחק')}\n\n"
        "שלח לי את מספר הנייד שלך (למשל 0501234567), או שתף אותו בכפתור למטה.\n"
        "לוי יצחק ישלחו לך SMS עם קוד אימות בן 6 ספרות.\n\n"
        + quote(esc("ההתחברות היא לחשבון שלך אצל לוי יצחק. אנחנו שומרים רק את המספר ואת אסימון הגישה, "
                    "ואפשר להתנתק בכל רגע עם /levi_logout."))
        + f"\n{i('לביטול: /cancel')}"
    )


def levi_phone_invalid() -> str:
    return "📵 המספר הזה לא נראה כמו נייד ישראלי תקין. שלח אותו בפורמט 05XXXXXXXX, או /cancel אם בא לך לבטל."


def levi_code_prompt(masked_phone: str) -> str:
    return (
        f"📩 ביקשתי מלוי יצחק לשלוח קוד — הוא בדרך ל־{b(masked_phone)}\n\n"
        "כשהוא מגיע, שלח לי כאן את 6 הספרות.\n"
        f"{i('לא הגיע? /levi לשליחה מחדש · /cancel לביטול')}"
    )


def levi_code_invalid() -> str:
    return "🔢 הקוד הוא 6 ספרות בדיוק — נראה שמשהו התפספס. נסה שוב, או /cancel לביטול."


def levi_code_wrong() -> str:
    return "❌ הקוד לא תואם. הצץ שוב ב־SMS ונסה להקליד אותו מחדש."


def levi_code_expired() -> str:
    return "⌛ הקוד כבר פג תוקף, קורה. שלח /levi ואבקש לך אחד חדש."


def levi_logged_in(name: str, masked_phone: str) -> str:
    return (
        f"✅ מעולה {_n(name)}, אתה מחובר ללוי יצחק!\n"
        f"📱 מספר: {b(masked_phone)}"
    )


def levi_already_logged_in(name: str, masked_phone: str) -> str:
    return (
        f"📗 {_n(name)}, אתה כבר מחובר ללוי יצחק עם {b(masked_phone)} — אין צורך להתחבר שוב.\n\n"
        "רוצה מספר אחר? יש כפתור למטה. להתנתקות: /levi_logout"
    )


def levi_error(reason: str) -> str:
    return f"⚠️ {esc(reason)}"


def levi_logged_out() -> str:
    return "👋 התנתקת מלוי יצחק, והנתונים שלך אצלנו נמחקו. תודה!"


def levi_not_logged_in() -> str:
    return "לא היית מחובר ללוי יצחק, אז אין מה לנתק 🙂 להתחברות: /levi"


def levi_cancelled() -> str:
    return "אין בעיה, ביטלתי את ההתחברות ללוי יצחק 👌"


def levi_intro(name: str) -> str:
    return (
        f"📗 {_n(name)}, מחירון {b('לוי יצחק')}\n\n"
        "רוצה לראות את מחיר המחירון? זה לוקח חצי דקה ⚡️\n"
        "1️⃣ שולח לי כאן את מספר הנייד\n"
        "2️⃣ לוי יצחק שולחים לך קוד ב-SMS, ישירות אליך\n"
        "3️⃣ מקליד את הקוד — ומקבל את המחיר\n\n"
        + quote(esc("אפשר להתנתק בכל רגע עם /levi_logout."))
    )


def levi_locked(name: str) -> str:
    return (
        f"🔒 {_n(name)}, {b('מחירון לוי יצחק')} הוא חלק ממנוי Premium.\n\n"
        f"שלח {code('/buy')} ותראה את החבילות 🛒"
    )


def levi_plate_prompt(masked_phone: str) -> str:
    return (
        f"📗 {b('בדיקת מחירון לוי יצחק')}\n"
        f"מחובר עם {b(masked_phone)}\n\n"
        "שלח לי מספר רכב ואבדוק לך את המחיר.\n"
        f"{i('/cancel לסיום · /levi_logout להתנתקות')}"
    )


def levi_plate_invalid() -> str:
    return "🔢 מספר רכב הוא 5–8 ספרות — נסה שוב, או /cancel אם סיימנו."


def levi_result(s: dict, more: bool = True) -> str:
    title = " ".join(str(p) for p in (s.get("manufacturer"), s.get("model")) if p) or "רכב"
    rows = [
        ("🔖 גרסה", s.get("trim")),
        ("📅 שנה", s.get("year")),
        ("🚘 סוג", s.get("type")),
        ("✨ רמת גימור", s.get("trim_level")),
        ("🛣️ עלייה לכביש", s.get("aliya")),
        ("⚙️ נפח מנוע", f"{int(s['engine_cc']):,} סמ\"ק" if s.get("engine_cc") else None),
    ]
    lines = [f"📗 {b(title)} · {code(s.get('plate', ''))}", ""]
    lines += [f"{label}: {esc(value)}" for label, value in rows if value]
    lines.append("")
    if s.get("price"):
        price = f"₪{int(s['price']):,}"
        lines.append(f"💰 {b('מחיר מחירון בסיס:')} {b(price)}")
        lines.append(i("לפני התאמה לק\"מ, ידיים וסוג בעלות"))
    else:
        lines.append(f"💰 {i('לרכב הזה לא התקבל מחיר בסיס מהמחירון')}")
    if more:
        lines.append("")
        lines.append(i("רוצה לבדוק עוד רכב? שלח מספר נוסף, או /cancel לסיום"))
    return "\n".join(lines)


# ─────────────────────────────────────────────
# Lookup flow
# ─────────────────────────────────────────────

def search_steps(name: str) -> list[str]:
    return [
        f"🔗 {esc(name)}, רגע אחד — מתחבר למאגר משרד התחבורה...",
        "📋 בודק רישוי ובעלויות...",
        "🔧 מציץ בהיסטוריית הטסטים...",
        "🔔 בודק אם יש ריקולים פתוחים...",
        "📊 כמעט שם — מכין את הדוח...",
    ]


def ask_plate(name: str) -> str:
    return (f"🔢 {_n(name)}, איזה רכב בודקים? שלח לי מספר רישוי (5–8 ספרות) "
            f"או מספר שלדה VIN (17 תווים), ואני על זה:")


def invalid_vin_length(name: str, got: int) -> str:
    return (
        f"🤔 {_n(name)}, זה נראה כמו מספר שלדה, אבל האורך לא מסתדר לי.\n"
        f"מספר שלדה (VIN) הוא בדיוק 17 תווים, ושלחת {got}. בדוק ברישיון ושלח שוב — "
        f"או שלח פשוט מספר רישוי בן 5–8 ספרות."
    )


def plate_too_long(name: str, got: int) -> str:
    return (
        f"🤔 {_n(name)}, מספר רישוי הוא עד 8 ספרות, ושלחת {got}.\n"
        f"אם התכוונת למספר שלדה (VIN), הוא בן 17 תווים כולל אותיות. שלח שוב ונתחיל."
    )


def invalid_plate(name: str) -> str:
    return (
        f"🤔 {_n(name)}, זה לא נראה לי כמו מספר רכב.\n"
        f"שלח מספר רישוי בן 5–8 ספרות, למשל {code('1234567')} — או מספר שלדה (VIN) בן 17 תווים."
    )


def maintenance(name: str) -> str:
    return (
        f"🔧 {_n(name)}, אני בתחזוקה קצרה כרגע\n\n"
        "חוזר אליך בקרוב — תודה על הסבלנות 🙏"
    )


def last_free_search(name: str) -> str:
    return (
        f"⚠️ {_n(name)}, שים לב — זו הבדיקה החינמית האחרונה שלך.\n"
        f"{i('אחריה אפשר להמשיך עם חבילה או קוד הטבה.')}"
    )


def not_found(name: str, plate: str) -> str:
    return (
        f"🔎 {_n(name)}, חיפשתי ולא מצאתי מידע על הרכב {b(plate)}.\n\n"
        + quote("שווה לבדוק שהמספר מדויק (עם או בלי מקפים) ולנסות שוב.")
    )


def lookup_error(name: str) -> str:
    return (
        f"😬 אופס {_n(name)}, משהו נתקע לי באמצע שליפת הנתונים.\n"
        "נסה שוב בעוד כמה שניות — בדרך כלל זה מסתדר."
    )


def result_intro(name: str, plate: str) -> str:
    return f"🔖 {_n(name)}, הנה מה שמצאתי על הרכב {code(plate)}:\n\n"


def result_quota_text(left: int, expires: Optional[str]) -> str:
    """Plain-text plan note under a result card (only for a live subscription)."""
    if expires:
        return '⭐ מסלול Premium פעיל — תוקף עד ' + fmt_expiry(expires)
    return '⭐ מסלול Premium קבוע'


def result_quota_footer(left: int, expires: Optional[str]) -> str:
    return f"\n{i(result_quota_text(left, expires))}"


LEVI_ROW_LABEL = "📗 מחירון לוי יצחק"
INS_ROW_LABEL = "🛡 ביטוח צד ג׳ / מקיף"


def insurance_more(name: str, plate: str, res: dict) -> str:
    """Insurers that were not checked automatically (blocked / need captcha or SMS), with their official pages."""
    lines = [f"🛡 {_n(name)}, בדיקת ביטוח לרכב {code(plate)} (נכון ל־{esc(res.get('date', ''))})", ""]
    if res.get("insured"):
        lines.append(f"✅ נמצאה פוליסה ב: {b(', '.join(res['insured']))}")
    else:
        lines.append(f"❔ לא מצאתי פוליסה ב־{len(res.get('no', []))} החברות שבדקתי אוטומטית.")
    pending = [(r["name"], r["url"]) for r in res.get("failed", [])] + [(r["name"], r["url"]) for r in res.get("manual", [])]
    if pending:
        lines += ["", "את אלו לא הצלחתי לבדוק אוטומטית (חסימה או אימות באתר החברה) — אפשר לבדוק ידנית:"]
        lines += [f"• {link(n, u) if u else esc(n)}" for n, u in pending]
    lines += ["", i("המידע לפי אתרי חברות הביטוח, לביטוח רכוש / צד ג׳ / מקיף — לא אישור משפטי.")]
    return "\n".join(lines)


def levi_calc_ask_km(name: str) -> str:
    return (
        f"⚖️ {_n(name)}, בוא נשקלל את המחיר לפי הרכב שלך.\n\n"
        f"כמה קילומטרים הוא עבר? שלח מספר (למשל {code('85000')})\n"
        f"{i('לביטול: /cancel')}"
    )


def levi_calc_km_invalid() -> str:
    return "🔢 שלח מספר קילומטרים תקין (בין 0 ל־999,999), או /cancel אם בא לך לבטל."


def levi_calc_ask_hands() -> str:
    return f"🖐 כמה ידיים עבר הרכב, {b('כולל הבעלים הנוכחי')}? בחר מספר, או פשוט שלח אותו."


def levi_calc_hands_invalid() -> str:
    return "🔢 מספר הידיים צריך להיות בין 1 ל־20. נסה שוב, או /cancel לביטול."


def levi_calc_ask_owner(idx: int, total: int) -> str:
    cur = " (הבעלות הנוכחית)" if idx == total else ""
    return f"👤 {b(f'יד {idx} מתוך {total}')}{esc(cur)}\nמה סוג הבעלות?"


MARKET_CMP_LABEL = "⚖️ מחירון מול יד2"


def levi_calc_result(s: dict, km: int, owner_names: list, price, compare: str = "") -> str:
    title = " ".join(str(p) for p in (s.get("manufacturer"), s.get("model"), s.get("year")) if p) or "רכב"
    lines = [
        f"⚖️ {b('שקלול מחיר — מחירון לוי יצחק')}",
        f"🚗 {esc(title)} · {code(s.get('plate', ''))}",
        f"🛣 קילומטראז': {b(f'{km:,}')}",
        f"🖐 ידיים: {b(len(owner_names))} ({esc(', '.join(owner_names))})",
        "",
    ]
    if price:
        lines.append(f"💰 {b('מחיר מחירון מותאם:')} {b(f'₪{int(price):,}')}")
        if s.get("price"):
            lines.append(i(f"מחיר בסיס: ₪{int(s['price']):,}"))
    else:
        lines.append(f"💰 {i('הפעם לא התקבל מחיר מותאם מהמחירון')}")
    if compare:
        lines.append(f"{MARKET_CMP_LABEL}: {esc(compare)}")
    lines += ["", i("הערכה לפי מחירון לוי יצחק, לא אישור רשמי")]
    return "\n".join(lines)


def result_card_rich(name: str, plate: str, summary_html: str, footer_text: str = "") -> str:
    """Result card for sendRichMessage (summary_html is already Rich HTML)."""
    footer = f"<p>\u200f<i>{esc(footer_text)}</i></p>" if footer_text else ""
    return (
        f"<p>\u200f🔖 {b(name)}, הנה מה שמצאתי על הרכב {code(plate)}:</p>"
        f"{summary_html}{footer}"
    )


def _car(label: str, plate: str) -> str:
    return f"{b(label)} ({code(plate)})" if label else f"הרכב {code(plate)}"


def _when_phrase(days_left: int) -> str:
    """'היום' / 'מחר' / 'בעוד N ימים' / 'אתמול' / 'לפני N ימים'."""
    if days_left == 0:
        return "היום"
    if days_left == 1:
        return "מחר"
    if days_left > 1:
        return f"בעוד {days_left} ימים"
    if days_left == -1:
        return "אתמול"
    return f"לפני {abs(days_left)} ימים"


def reminder_set(name: str, plate: str, label: str, tokef: str, days_left: int) -> str:
    when = fmt_date(tokef)
    if days_left < 0:
        timing = f"הטסט כבר פג ב-{b(when)} — כדאי לחדש בהקדם. כשתחדש, אעדכן את התאריך בעצמי."
    elif days_left <= 1:
        timing = f"הטסט פג {_when_phrase(days_left)} ({b(when)}) — כדאי לטפל בזה בהקדם."
    elif days_left <= 7:
        timing = f"הטסט פג ב-{b(when)} ({_when_phrase(days_left)}). אדאג להזכיר לך שוב יום לפני."
    elif days_left <= 30:
        timing = f"הטסט פג ב-{b(when)} ({_when_phrase(days_left)}). אזכיר לך שוב שבוע לפני ויום לפני."
    else:
        timing = f"הטסט בתוקף עד {b(when)}. אשלח לך תזכורת חודש לפני, שבוע לפני ויום לפני — שלא יתפוס אותך בהפתעה."
    return f"🔔 סגור, {_n(name)}! מעכשיו אני זוכר את הטסט של {_car(label, plate)}\n\n{timing}"


def reminder_no_date(name: str) -> str:
    return f"🤷 {_n(name)}, אין לי תאריך תוקף טסט לרכב הזה, אז אין לי על מה להזכיר. התאריך מופיע ברישיון הרכב."


def reminders_disabled(name: str) -> str:
    return f"⏸ {_n(name)}, תזכורות הטסט כבויות כרגע. נסה שוב מאוחר יותר, בסדר?"



def test_reminder(name: str, plate: str, label: str, tokef: str, days_left: int) -> str:
    car = _car(label, plate)
    when = b(fmt_date(tokef))
    if days_left > 7:
        head, body = f"📅 {_n(name)}, תזכורת קטנה: מתקרב הטסט של {car}", f"התוקף עד {when} ({_when_phrase(days_left)}). שווה לקבוע תור מראש ולא לחכות לרגע האחרון."
    elif days_left > 1:
        head, body = f"⚠️ {_n(name)}, נשארו {days_left} ימים לטסט של {car}", f"התוקף עד {when} — זה הזמן לטפל בזה."
    elif days_left == 1:
        head, body = f"🔴 {_n(name)}, מחר מסתיים הטסט של {car}!", f"היום האחרון הוא {when}."
    elif days_left == 0:
        head, body = f"⏰ {_n(name)}, היום פג תוקף הטסט של {car}", "כדאי לחדש היום, שלא תיסע בלי טסט בתוקף."
    else:
        head, body = f"🚫 {_n(name)}, הטסט של {car} פג {_when_phrase(days_left)}", f"התוקף הסתיים ב-{when}. כשתחדש, אעדכן את התאריך בעצמי."
    return f"{head}\n\n{body}\n\n" + quote(i("כבר חידשת? מעולה — אין צורך לעשות כלום, אעדכן את התאריך בעצמי."))


def compare_ask_second(name: str, plate: str) -> str:
    return f"⚖️ {_n(name)}, קיבלתי את הרכב הראשון: {code(plate)}.\nעכשיו שלח את מספר הרכב השני להשוואה:"


def compare_need_two(name: str) -> str:
    return (
        f"⚖️ {_n(name)}, להשוואה אני צריך שני מספרי רכב.\n"
        f"שלח ככה: {code('/compare 1234567 7654321')}"
    )


def compare_not_enough(name: str) -> str:
    return f"🔒 {_n(name)}, השוואה בודקת שני רכבים ולכן צורכת שתי בדיקות — ואין לך מספיק כרגע.\nאפשר לבחור חבילה עם /buy."


def feature_locked(name: str, feature: str) -> str:
    return (
        f"🔒 {_n(name)}, {b(feature)} הוא חלק ממנוי Premium.\n\n"
        f"שלח {code('/buy')} ותראה את החבילות 🛒"
    )


def compare_same(name: str) -> str:
    return f"🤔 {_n(name)}, זה אותו רכב פעמיים 🙂 שלח מספר אחר להשוואה."


def compare_failed(name: str, plate: str) -> str:
    return f"🔎 {_n(name)}, לא מצאתי מידע על הרכב {code(plate)}, אז אין לי עם מה להשוות. בדוק את המספר ונסה שוב."


def history_table_intro(name: str) -> str:
    return f"📜 {_n(name)}, הנה הרכבים שחיפשת לאחרונה:"


def pdf_preparing(name: str) -> str:
    return f"📄 {esc(name)}, מכין לך את קובץ הדוח... שנייה אחת."


def pdf_caption(plate: str) -> str:
    return f"📄 דוח רכב {plate}"


def pdf_failed(name: str) -> str:
    return f"😕 {esc(name)}, לא הצלחתי ליצור את הדוח הפעם. נסה שוב בעוד רגע."


def no_report_to_share(name: str) -> str:
    return f"🤷 {esc(name)}, אין לי דוח לשתף כרגע. חפש רכב ונסה שוב."


def no_report_for_pdf(name: str) -> str:
    return f"🤷 {esc(name)}, אין לי רכב להפיק ממנו דוח כרגע. חפש רכב ונסה שוב."


def history_list(name: str) -> str:
    return (
        f"📜 {_n(name)}, הנה הרכבים שחיפשת לאחרונה:\n"
        f"{i('לחץ על מספר רכב כדי לראות אותו שוב — בלי לנכות בדיקה')}"
    )


def history_empty(name: str) -> str:
    return f"📜 {esc(name)}, עוד לא חיפשת אצלי רכבים. שלח מספר רכב ונתחיל! 🚗"


# ─────────────────────────────────────────────
# Commerce
# ─────────────────────────────────────────────

def packages_intro(name: str) -> str:
    return f"🛒 {_n(name)}, כאן בוחרים מסלול Premium.\nפתח את התפריט ותראה מה יש 👇"


def buy_intro(name: str) -> str:
    return f"💳 {_n(name)}, מוכן להמשיך? לחץ על הכפתור ואפתח לך את חנות המסלולים 👇"


def package_details(name: str, label: str, desc: str, price) -> str:
    return (
        f"💳 {_n(name)}, בחירה טובה — {b(label)}\n\n"
        f"• {esc(desc)}\n"
        f"• מחיר: {b(f'₪{price}')}\n\n"
        f"{b('איך משלמים?')}\n"
        "1️⃣ לוחץ על כפתור התשלום למטה\n"
        "2️⃣ משלים את התשלום\n"
        "3️⃣ חוזר לכאן ולוחץ <b>שילמתי</b>, כדי שנדע לאשר\n\n"
        + quote("הגישה נפתחת אחרי אישור ידני של המנהל — בדרך כלל תוך כמה דקות ⏱️")
    )


def payment_request_sent(name: str) -> str:
    return (
        f"✅ תודה {_n(name)}, העברתי את הבקשה למנהל!\n\n"
        "ברגע שהתשלום יאומת, הגישה תיפתח אצלך — בדרך כלל תוך כמה דקות ⏱️\n"
        f"{i('אעדכן אותך כאן בצ׳אט.')}"
    )


def purchase_request_received(name: str) -> str:
    return (
        f"✅ {_n(name)}, קיבלנו את הבקשה שלך, תודה!\n\n"
        "נחזור אליך בהקדם, מיד אחרי אישור התשלום.\n\n"
        + quote(f"📝 ציין בהודעה: {b('CarInfo')}")
    )


def payment_approved(name: str, label: str, desc: str) -> str:
    return (
        f"🎉 יש, {_n(name)} — התשלום אושר!\n\n"
        f"📦 {b(label)}\n"
        f"🔍 {esc(desc)} נוספו לחשבון שלך\n\n"
        "יאללה, שלח מספר רכב ונתחיל 🚗"
    )


def payment_approved_simple(name: str, searches: int) -> str:
    if searches == -1:
        return (
            f"🎉 {_n(name)}, מסלול Premium שלך פעיל!\n"
            "כל הפיצ'רים פתוחים לך ל־30 הימים הקרובים 🚗"
        )
    return (
        f"🎉 {_n(name)}, התשלום אושר, תודה!\n"
        f"נוספו לך {b(_count(searches, 'יום מנוי', 'ימי מנוי'))}. אפשר להתחיל מיד 🚗"
    )


def payment_declined(name: str, label: str = "") -> str:
    pkg = f"📦 {esc(label)}\n" if label else ""
    return (
        f"😕 {_n(name)}, לא הצלחנו לאמת את התשלום הפעם\n"
        f"{pkg}\n"
        + quote("משהו לא ברור? כתוב לנו בצ'אט המנהל ונסדר את זה יחד 💬")
    )


def payment_received(name: str, searches: int, amount_ils) -> str:
    return (
        f"✅ {_n(name)}, התשלום התקבל, תודה רבה!\n\n"
        f"נוספו לך {b(_count(searches, 'יום מנוי', 'ימי מנוי'))}\n"
        f"סכום שחויב: {b(f'₪{amount_ils}')}\n\n"
        "שמח שאתה איתנו 🙏"
    )


def grant_update(name: str, searches: int, expires: str = "") -> str:
    from src.tz import il_now
    today = il_now().strftime("%d/%m/%Y")
    head = f"🔔 היי {_n(name)}, עדכון קטן על המנוי שלך:\n\n"
    footer = "\n\n" + quote("רוצה לראות מה כלול במנוי? הכול מחכה בתפריט <b>רכישת מנויים</b>.")
    if searches == 0:
        return f"{head}📦 מסוג: {b('מסלול FREE')}\n📅 החל מ: {today}{footer}"
    if searches == -2:
        return (
            f"{head}📦 מסוג: {b('גישה חופשית ♾️')}\n📅 החל מ: {today}\n"
            f"⏰ בתוקף: {b('ללא הגבלת זמן')}{footer}"
        )
    if searches == -1:
        end = f"\n⏰ בתוקף עד: {b(fmt_expiry(expires))}" if expires else ""
        return f"{head}📦 מסוג: {b('מנוי חודשי')}\n📅 החל מ: {today}{end}{footer}"
    end = f"\n⏰ בתוקף עד: {b(fmt_expiry(expires))}" if expires else ""
    return f"{head}📦 נוספו: {b(_count(searches, 'יום מנוי', 'ימי מנוי'))} ⭐\n📅 החל מ: {today}{end}{footer}"


def grant_cmd(name: str, searches: int, summary: str) -> str:
    """Notification after `/admin grant`."""
    if searches == -2:
        return f"🎖️ {_n(name)}, קיבלת גישה חופשית ללא הגבלת זמן!\nחפש רכבים כמה שתרצה 🚗"
    if searches == -1:
        return f"🎉 {_n(name)}, המנוי החודשי שלך אושר!\n\n{esc(summary)}\n\nחפש רכבים כמה שתרצה 🚗"
    return f"🎉 {_n(name)}, נוספו לך {b(_count(searches, 'יום מנוי', 'ימי מנוי'))}!\nכל פיצ'רי הפרימיום פתוחים לך עכשיו 🚗"


def promo_welcome(name: str, label: str, duration_text: str, expires_text: str) -> str:
    return (
        f"🎉 {_n(name)}, ברוך הבא — ויש גם מתנת הצטרפות!\n\n"
        "בזכות המבצע הפעיל מגיע לך:\n"
        f"✨ {b(label)}\n"
        f"⏱ {esc(duration_text)}{esc(expires_text)}"
    )


def product_delivered(name: str, label: str, ref: str, content: str) -> str:
    one_liner = "\n" not in content and len(content) <= 200 and "http" not in content
    body = code(content) if one_liner else esc(content)
    return (
        f"🎉 {_n(name)}, ההזמנה שלך מוכנה, תהנה!\n\n"
        f"📦 {b(label)}\n"
        f"🔖 מס' הזמנה: {code(ref)}\n\n"
        f"{body}"
    )


# ─────────────────────────────────────────────
# Social: referrals, support, broadcasts
# ─────────────────────────────────────────────

def referral_bonus(name: str, friend: str, bonus: int) -> str:
    return (
        f"🎉 {_n(name)}, חבר חדש הצטרף דרך הלינק שלך — כל הכבוד!\n\n"
        f"👤 {esc(friend)} הצטרף לבוט\n"
        f"🎁 ובתמורה קיבלת {b(_count(bonus, 'יום מנוי', 'ימי מנוי'))} בונוס!"
    )


def referral_bonus_days(name: str, friend: str, days: int, expires: str, started: bool = False) -> str:
    what = "קיבלת מסלול Premium ל" if started else "הארכתי לך את מסלול ה-Premium ב-"
    return (
        f"🎉 {_n(name)}, חבר חדש הצטרף דרך הלינק שלך — כל הכבוד!\n\n"
        f"👤 {esc(friend)} הצטרף לבוט\n"
        f"🎁 {what}{b(_count(days, 'יום אחד', 'ימים'))} — עד {b(fmt_expiry(expires))}"
    )


def referral_joined_permanent(name: str, friend: str) -> str:
    return (
        f"🎉 {_n(name)}, חבר חדש הצטרף דרך הלינק שלך — כל הכבוד!\n\n"
        f"👤 {esc(friend)} הצטרף לבוט\n"
        "⭐ יש לך כבר מסלול Premium קבוע, אז אין מה להאריך — אבל תודה שאתה מספר עלינו!"
    )


def referral_joined(name: str, friend: str) -> str:
    return (
        f"🎉 {_n(name)}, חבר חדש הצטרף דרך הלינק שלך — כל הכבוד!\n\n"
        f"👤 {esc(friend)} הצטרף לבוט"
    )


def referral_rejected(name: str, friend: str) -> str:
    return (
        f"ℹ️ {_n(name)}, הפעם לא אוכל לתת בונוס הפניה\n\n"
        f"{esc(friend)} כבר משתמש בבוט.\n"
        + quote("הבונוס ניתן רק על חברים חדשים שמצטרפים לראשונה — אבל תודה על הניסיון!")
    )


def admin_chat_sent(name: str) -> str:
    return (
        f"💬 {_n(name)}, ההודעה שלך אצל המנהל!\n\n"
        "נחזור אליך בהקדם.\n\n"
        + quote("רוצה להוסיף משהו? פשוט השב (Reply) להודעה הזו.")
    )


def admin_chat_relayed(name: str) -> str:
    return f"✅ {esc(name)}, העברתי את ההודעה למנהל. נחזור אליך בהקדם."


def open_admin_chat(name: str) -> str:
    return f"💬 {_n(name)}, לחץ על הכפתור ותיפתח שיחה עם המנהל:"


def ticket_reply(name: str, subject: str, reply: str) -> str:
    return (
        f"💬 {_n(name)}, חזרנו אליך — יש תגובה חדשה לפנייה שלך\n\n"
        f"📋 {b('נושא:')} {esc(subject)}\n\n"
        + quote(esc(reply[:500]))
    )


def admin_dm(name: str, text: str) -> str:
    """A direct message from the admin to a user."""
    return f"📩 היי {_n(name)}, המנהל שלח לך הודעה:\n\n{esc(text)}"


def broadcast(name: str, text: str) -> str:
    return f"📢 היי {_n(name)},\n\n{esc(text)}"


def optout(name: str) -> str:
    return (
        f"🔕 {_n(name)}, הסרתי אותך מרשימת השידורים, כמו שביקשת\n\n"
        "לא תקבל יותר הודעות שידור מאיתנו.\n"
        + quote(
            "הודעות מערכת חיוניות (כמו אישורי רכישה) עדיין יישלחו.\n"
            f"לחזרה לרשימה שלח {code('/optin')}"
        )
    )


def optin(name: str) -> str:
    return (
        f"🔔 {_n(name)}, ברוך השב לרשימת השידורים! שמחים שחזרת\n\n"
        "נשלח לך עדכונים ומבצעים מדי פעם 🎁"
    )


def expiry_reminder(name: str, days: int) -> str:
    if days == 30:
        return (
            f"📅 {_n(name)}, תזכורת קטנה ממני: עוד חודש המנוי שלך מסתיים\n\n"
            "אפשר לחדש מראש ולהמשיך ליהנות בלי הפסקה."
        )
    if days == 7:
        return (
            f"⚠️ {_n(name)}, עוד שבוע המנוי שלך מסתיים\n\n"
            "אם בא לך להמשיך איתנו, אפשר לחדש כבר עכשיו."
        )
    if days == 1:
        return (
            f"🔴 {_n(name)}, המנוי שלך מסתיים מחר!\n\n"
            "מחר הוא היום האחרון — אפשר לחדש עוד היום, שלא תפספס."
        )
    return (
        f"⏰ {_n(name)}, המנוי שלך הסתיים היום\n\n"
        "היה כיף איתך! אם תרצה להמשיך, אפשר לחדש את מסלול ה-Premium בכל רגע 🛒"
    )


# ─────────────────────────────────────────────
# Yad2 alerts
# ─────────────────────────────────────────────

def watch_started(name: str, label: str, count: int) -> str:
    return (
        f"🔍 {_n(name)}, מעכשיו אני עוקב בשבילך ביד2!\n\n"
        f"🚗 {b(label)}\n"
        f"✅ כרגע יש {count} מודעות תואמות.\n"
        "ברגע שתעלה מודעה חדשה, אשלח לך התראה כאן.\n\n"
        + quote(
            "שים לב: קבלת ההתראות תלויה בזמינות השירות ועשויה להתעכב. "
            "המידע מסופק כשירות בלבד ואינו מובטח כמלא או מעודכן בזמן אמת."
        )
    )


def watch_alert(
    name: str, label: str, count: int, top_price: str, top_details: str,
    top_link: str, search_url: str,
) -> str:
    count_word = "מודעה חדשה" if count == 1 else "מודעות חדשות"
    if top_link:
        cta = link("🆕 פתח את המודעה החדשה ביותר", top_link)
        more = f"\n{link(f'ראה את כל {count} המודעות ביד2', search_url)}" if count > 1 else ""
    else:
        cta = link("🆕 ראה את המודעות החדשות ביד2", search_url)
        more = ""
    details = f"\n{esc(top_details)}" if top_details else ""
    return (
        f"👋 היי {_n(name)}! מצאתי בשבילך {b(f'{count} {count_word}')} שמתאימות לחיפוש שלך.\n\n"
        f"🚗 {b(label)}\n"
        f"💰 {esc(top_price)}{details}\n\n"
        f"{cta}{more}"
    )


# ─────────────────────────────────────────────
# Admin-facing (HTML as well, for one parse mode everywhere)
# ─────────────────────────────────────────────

def admin_panel(name: str, stats: dict) -> str:
    return (
        f"🛠 {_n(name)}, זה פאנל הניהול של {b('CarInfo')}\n\n"
        f"👤 משתמשים: {b(stats['total_users'])} | פעילים השבוע: {b(stats['active_week'])}\n"
        f"🔍 בדיקות: {b(stats['total_searches'])}\n"
        f"🔑 קודים: {b(str(stats['used_codes']) + '/' + str(stats['total_codes']))} נוצלו"
    )


def admin_stats_detail(stats: dict) -> str:
    return (
        f"📊 {b('סטטיסטיקות מפורטות')}\n\n"
        f"• סה\"כ משתמשים: {b(stats['total_users'])}\n"
        f"• פעילים השבוע: {b(stats['active_week'])}\n"
        f"• פעילים החודש: {b(stats['active_month'])}\n"
        f"• סה\"כ בדיקות שבוצעו: {b(stats['total_searches'])}\n"
        f"• קודים שנוצרו: {b(stats['total_codes'])}\n"
        f"• קודים שנוצלו: {b(stats['used_codes'])}"
    )


def admin_stats_short(stats: dict) -> str:
    return (
        f"📊 {b('סטטיסטיקות')}\n\n"
        f"• משתמשים: {b(stats['total_users'])} | פעילים השבוע: {b(stats['active_week'])}\n"
        f"• בדיקות שבוצעו: {b(stats['total_searches'])}\n"
        f"• קודים: {b(str(stats['used_codes']) + '/' + str(stats['total_codes']))} נוצלו"
    )


def admin_settings(free: int, maintenance_on: bool, rich_on: bool = False,
                   reminders_on: bool = False, garage_sync_on: bool = False,
                   mirror_on: bool = False, mirror_bound: bool = False) -> str:
    maint = "🔴 פעיל" if maintenance_on else "🟢 כבוי"

    def onoff(v: bool) -> str:
        return "🟢 פעיל" if v else "⚪ כבוי"

    return (
        f"⚙️ {b('הגדרות בוט')}\n\n"
        f"• ימי ניסיון Premium למשתמש חדש: {b(free)}\n"
        f"• מצב תחזוקה: {b(maint)}\n"
        f"• תוצאת חיפוש כטבלה: {b(onoff(rich_on))}\n"
        f"• תזכורות טסט: {b(onoff(reminders_on))}\n"
        f"• תזכורת אוטומטית לרכבי המוסך: {b(onoff(garage_sync_on))}\n"
        f"• מראה פעולות לקבוצה: {b(onoff(mirror_on))}"
        + ("" if mirror_bound else "\n  ↳ כדי לקשר: שלח /mirror_set עם קישור לטופיק, או /mirror_here בתוך הטופיק")
    )


ADMIN_BLOCK_LIST = (
    f"🚫 {b('חסימת משתמשים')}\n\n🔴 = חסום כעת\nלחץ על משתמש כדי לחסום / לשחרר:"
)


def admin_new_user(display: str, full_name: str, user_id: int, total: int) -> str:
    return (
        f"👋 {b('משתמש חדש הצטרף!')}\n\n"
        f"👤 {esc(display)}\n"
        f"📛 {esc(full_name)}\n"
        f"🆔 ID: {code(user_id)}\n\n"
        f"👥 סה\"כ משתמשים: {b(total)}"
    )


def admin_chat_request(display: str, full_name: str, user_id: int) -> str:
    return (
        f"💬 {b('פנייה חדשה למנהל!')}\n\n"
        f"👤 משתמש: {esc(display)}\n"
        f"📛 שם: {esc(full_name)}\n"
        f"🆔 ID: {code(user_id)}"
    )


def admin_buy_request(display: str, full_name: str, user_id: int) -> str:
    return (
        f"💰 {b('בקשת רכישה חדשה!')}\n\n"
        f"👤 משתמש: {esc(display)}\n"
        f"📛 שם: {esc(full_name)}\n"
        f"🆔 ID: {code(user_id)}\n\n"
        f"לפתיחת גישה:\n{code(f'/admin grant {display} 50')}"
    )


def admin_payment_request(who: str, user_id: int, label: str, price, ref: str = "") -> str:
    ref_line = f"\n🔑 ref: {code(ref)}" if ref else ""
    src = " (Mini App)" if ref else ""
    return (
        f"💰 {b('בקשת אישור תשלום' + src + '!')}\n\n"
        f"👤 {esc(who)}\n"
        f"🆔 ID: {code(user_id)}\n"
        f"📦 {esc(label)}\n"
        f"💵 ₪{esc(price)}{ref_line}\n\n"
        "לאחר אימות התשלום לחץ אשר 👇"
    )


def admin_ticket(ticket_id: int, who: str, user_id: int, subject: str, message: str) -> str:
    return (
        f"🎫 {b(f'פנייה חדשה #{ticket_id}')}\n"
        f"👤 {esc(who)} (ID: {code(user_id)})\n"
        f"📋 {b('נושא:')} {esc(subject)}\n\n"
        + quote(esc(message[:500]))
    )


def admin_user_reply(display: str, full_name: str, user_id: int, text: str) -> str:
    return (
        f"↩️ {b('תגובה ממשתמש')}\n\n"
        f"👤 {esc(display)} | 📛 {esc(full_name)} | 🆔 ID: {code(user_id)}\n\n"
        f"{esc(text)}"
    )


def admin_payment_received(who: str, searches: int, amount_ils) -> str:
    return (
        f"💰 {b('תשלום חדש!')}\n\n"
        f"👤 {esc(who)}\n"
        f"🔍 {searches} בדיקות\n"
        f"💵 ₪{esc(amount_ils)}"
    )


def admin_order(status_txt: str, ref: str, user_txt: str, member_id, label: str, amount) -> str:
    return (
        f"{esc(status_txt)}\n"
        f"🔖 הזמנה: {code(ref)}\n"
        f"👤 משתמש: {esc(user_txt)}  #{esc(member_id or '—')}\n"
        f"📦 מוצר: {esc(label)}\n"
        f"💰 סכום: ₪{esc(amount)}"
    )


def admin_delivery_needed(ref: str, user_id: int, label: str) -> str:
    return (
        f"📦 {b('הזמנת מוצר ממתינה למשלוח ידני')}\n"
        f"🔖 הזמנה: {code(ref)}\n"
        f"👤 משתמש: {code(user_id)}\n"
        f"📦 מוצר: {esc(label)}\n\n"
        "לחץ על הכפתור כדי לשלוח את תוכן ההזמנה ללקוח."
    )


def admin_order_delivered(user_txt: str, user_id: int, label: str, price, ref: str, content: str, auto: bool) -> str:
    kind_txt = "אוטומטית" if auto else "ידנית"
    return (
        f"🔒 {b('הודעה למנהל בלבד')}\n\n"
        f"✅ {b(f'הזמנת מוצר הושלמה ({kind_txt})')}\n\n"
        f"👤 {esc(user_txt)} (ID: {code(user_id)})\n"
        f"🛒 מוצר: {esc(label)}\n"
        f"💰 מחיר: ₪{esc(price)}\n"
        f"🆔 הזמנה #{esc(ref)}\n\n"
        f"📦 {b('נשלח:')}\n{esc(content)}"
    )


def plate_watch_info(name: str, plate: str) -> str:
    return (
        f"👀 {_n(name)}, רוצה שאעקוב אחרי הרכב {esc(str(plate))}?\n\n"
        "איך זה עובד? פעם ביום אני בודק את הרכב במרשם משרד התחבורה, "
        "ואם משהו השתנה — בעלות, טסט, קילומטראז' (כולל ירידה חשודה), צבע, "
        "ריקול, סטטוס לא פעיל/גרוטאה, יבוא אישי או תג נכה — "
        "מיד אשלח לך הודעה כאן עם מה שהשתנה.\n\n"
        "אפשר לעקוב אחרי עד 10 רכבים, ולהפסיק בכל רגע מההודעה או ממסך המעקבים. "
        "המעקב הוא חלק ממנוי Premium.\n\n"
        "להפעיל מעקב אחרי הרכב הזה?"
    )


def plate_watch_set(name: str, plate: str, label: str) -> str:
    car = _car(label, plate)
    return (
        f"👀 סגור, {_n(name)} — מעכשיו אני עוקב אחרי {car}.\n\n"
        "אם ישתנה משהו במרשם — בעלות, טסט, קילומטראז', ריקול או סטטוס — "
        "אשלח לך הודעה כאן. אני בודק פעם ביום."
    )


def plate_watch_change(name: str, plate: str, label: str, lines: list) -> str:
    car = _car(label, plate)
    body = "\n".join(f"• {esc(line)}" for line in lines)
    return f"👀 {_n(name)}, שים לב — משהו השתנה ברכב שאתה עוקב אחריו, {car}:\n\n{body}"
