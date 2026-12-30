"""
FastAPI app — serves REST API + React static files.
Replaces the simple health server. Runs on the same PORT as before.
"""
import asyncio
import hashlib
import hmac
import json
import os
import time
from urllib.parse import parse_qsl

from typing import Optional

from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from src.features import feature_open, levi_open, insurance_open, yad2_market_authorized
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel

BOT_TOKEN    = os.environ.get("TELEGRAM_BOT_TOKEN", "")
ADMIN_ID     = int(os.environ.get("ADMIN_TELEGRAM_ID", "594206475"))
PAYPAL_ME    = os.environ.get("PAYPAL_ME", "https://paypal.me/carinfo")
PAYBOX_URL   = os.environ.get("PAYBOX_URL", "https://links.payboxapp.com/xjZpYBP2n3b")
BOT_USERNAME = os.environ.get("BOT_USERNAME", "israelcarinfobot")
WEBAPP_URL   = os.environ.get("WEBAPP_URL") or os.environ.get("RENDER_EXTERNAL_URL", "https://carinfo-bot.onrender.com")

# Changes every deploy (Render sets RENDER_GIT_COMMIT automatically) so the
# webapp can detect a new release and force-reload instead of running stale
# cached JS. Falls back to process start time for non-Render environments.
APP_VERSION = "1794000017"

api = FastAPI()

api.add_middleware(GZipMiddleware, minimum_size=800)
api.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class _MiniAppMirrorMiddleware:
    """Pure-ASGI hook: after an authenticated /api/ request has been answered, report the user's
    action to the activity mirror. Adds nothing to the response and never raises into it."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/") or scope["path"].startswith("/api/admin"):
            return await self.app(scope, receive, send)
        status = {"code": 0}
        body = bytearray()

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            elif message["type"] == "http.response.body" and status["code"] >= 400 and len(body) < 4096:
                body.extend(message.get("body") or b"")   # error detail only, for the mirror text
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            try:
                from src import mirror
                if await mirror.miniapp_active():
                    init = next((v.decode("latin-1") for k, v in scope["headers"] if k == b"x-init-data"), "")
                    user = _validate_init_data(init) if init else None
                    if user:
                        detail = ""
                        if body:
                            try:
                                detail = str(json.loads(bytes(body)).get("detail") or "")
                            except Exception:
                                detail = ""
                        await mirror.record_miniapp(user, scope["method"], scope["path"], status["code"], detail)
            except Exception:
                pass


api.add_middleware(_MiniAppMirrorMiddleware)


@api.exception_handler(Exception)
async def _unhandled_error(request: Request, exc: Exception):
    import logging
    logging.getLogger("api").error("Unhandled API error %s %s: %s",
                                   request.method, request.url.path, exc, exc_info=exc)
    try:
        from src.error_alerts import format_alert
        from src.notifier import notify_admin_text
        text = format_alert(f"api {request.method} {request.url.path}", exc)
        if text:
            await notify_admin_text(text)
    except Exception:
        pass
    return JSONResponse(status_code=500, content={"detail": "server_error"})


def _validate_init_data(init_data: str) -> dict | None:
    """Validate Telegram WebApp initData HMAC. Returns user dict or None."""
    if not init_data or not BOT_TOKEN:
        return None
    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    hash_val = parsed.pop("hash", None)
    if not hash_val:
        return None
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, hash_val):
        return None
    user_str = parsed.get("user")
    return json.loads(user_str) if user_str else {}


_CONSENT_EXEMPT = {"/api/user", "/api/user/consent", "/api/user/account"}


async def _get_user(request: Request) -> dict:
    init_data = request.headers.get("X-Init-Data", "")
    user = _validate_init_data(init_data)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid init data")
    # Using the service requires having started the bot (= accepted the terms).
    # A user who deleted their account must /start again; /api/user stays open
    # so the app can tell them so.
    uid = int(user["id"])
    if uid != ADMIN_ID and request.url.path not in _CONSENT_EXEMPT:
        from src.users import consent_state
        if await consent_state(uid) != "ok":
            raise HTTPException(status_code=403, detail="consent_required")
    return user


async def _require_admin(user: dict = Depends(_get_user)) -> dict:
    if user.get("id") != ADMIN_ID:
        raise HTTPException(status_code=403, detail="Admin only")
    return user


async def _ensure_not_maintenance(user: dict) -> None:
    """Block lookups with 503 'maintenance' while the admin has maintenance mode on.
    The admin is exempt so the service can still be verified. Same rule as bot.handle_plate."""
    if int(user["id"]) == ADMIN_ID:
        return
    from src.db import get_bot_setting
    if (await get_bot_setting("maintenance")) == "1":
        raise HTTPException(status_code=503, detail="maintenance")


# ── Startup ─────────────────────────────────────────────────────────────────
@api.on_event("startup")
async def _startup():
    from src.users import load_welcome_settings
    from src.db import execute as _dbexec
    try:
        await load_welcome_settings()
    except Exception:
        pass
    try:
        # Fetch 'created' orders about to be expired (notify admin before expiring)
        stale_r = await _dbexec(
            "SELECT ref FROM paypal_transactions WHERE status='created' "
            "AND created_at < datetime('now', '-30 minutes')"
        )
        stale_refs = [row[0] for row in (stale_r.rows or [])]
        # Mark stale 'created'/'intent' transactions (> 30 min) as expired
        await _dbexec(
            "UPDATE paypal_transactions SET status='expired', updated_at=datetime('now') "
            "WHERE status IN ('created','intent') AND created_at < datetime('now', '-30 minutes')"
        )
        # Notify admin for each expired 'created' order
        for ref in stale_refs:
            try:
                await _order_notify(ref, "expired")
            except Exception:
                pass
        # Delete matching stale pending_payments
        await _dbexec(
            "DELETE FROM pending_payments WHERE created_at < datetime('now', '-30 minutes')"
        )
    except Exception:
        pass


# ── Health ──────────────────────────────────────────────────────────────────
@api.api_route("/health", methods=["GET", "HEAD"])
async def health():
    return {"ok": True}


# ── Public ──────────────────────────────────────────────────────────────────
@api.get("/api/packages")
async def list_packages():
    from src.packages import get_packages
    pkgs = await get_packages(active_only=True)
    return [{"id": p[0], "label": p[1], "searches": p[2], "price": p[3], "image_url": p[4], "display_order": p[5], "duration_months": p[6] if len(p) > 6 else 1, "features": p[7] if len(p) > 7 else [], "chips": p[8] if len(p) > 8 else [], "package_type": p[9] if len(p) > 9 else "searches"} for p in pkgs]


@api.get("/api/admin/plans")
async def admin_list_plans(_: dict = Depends(_require_admin)):
    """Subscription plans an admin can pick for a benefit / code / welcome gift: the active unlimited
    (searches = -1) packages. `default` marks the one used when no plan is chosen."""
    from src.packages import get_packages
    from src.users import default_plan_id
    default = await default_plan_id()
    return [{"id": p[0], "label": p[1], "default": p[0] == default}
            for p in await get_packages(active_only=True) if p[2] == -1 and p[9] == "searches"]


@api.get("/api/payment-methods")
async def list_payment_methods():
    from src.payment_methods import get_payment_methods
    return await get_payment_methods(active_only=True)


@api.get("/api/banners")
async def list_banners(page: Optional[str] = None):
    from src.banners import get_banners
    return [_banner_json(b) for b in await get_banners(active_only=True, page=page)]


@api.get("/api/products")
async def list_products():
    from src.products import get_products, available_stock_count
    prods = await get_products(active_only=True)
    out = []
    stocks = await asyncio.gather(*(available_stock_count(p[0], p[5]) for p in prods))
    for p, stock in zip(prods, stocks):
        (pid, name, description, image_url, price, delivery_type, delivery_time_note, quantity_stock,
         display_order, is_active, availability_status, features) = p
        out.append({
            "id": pid, "name": name, "description": description, "image_url": image_url,
            "price": price, "delivery_type": delivery_type, "delivery_time_note": delivery_time_note,
            "display_order": display_order, "in_stock": stock > 0, "stock_count": stock,
            "availability_status": availability_status, "features": features,
        })
    return out


@api.get("/api/report-layout")
async def public_report_layout():
    """Order/visibility of the report components (set by the admin). Public: it contains no user data."""
    from src.report_layout import get_layout
    return await get_layout()


class ReportLayoutBody(BaseModel):
    summary: Optional[list] = None
    full: Optional[list] = None
    reset: bool = False


@api.get("/api/admin/report-layout")
async def admin_get_report_layout(_: dict = Depends(_require_admin)):
    from src.report_layout import get_layout, default_layout, catalog
    return {"layout": await get_layout(), "defaults": default_layout(), "components": catalog()}


@api.post("/api/admin/report-layout")
async def admin_set_report_layout(body: ReportLayoutBody, _: dict = Depends(_require_admin)):
    from src.report_layout import save_layout, reset_layout
    if body.reset:
        return {"layout": await reset_layout()}
    return {"layout": await save_layout({"summary": body.summary, "full": body.full})}


# ── Levi Yitzhak price list, registered insurer, Levi-vs-Yad2 (Mini App + admin tab) ──────────────────────

class LeviPhoneBody(BaseModel):
    phone: str


class LeviCodeBody(BaseModel):
    code: str


class LeviPlateBody(BaseModel):
    plate: str


class LeviCalcBody(BaseModel):
    km: int
    owner_ids: list[str]   # one ownership-type id per hand, current hand last


def _levi_http_error(e: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


def _digits(plate: str) -> str:
    import re
    return re.sub(r"\D", "", plate or "")


async def _resolve_plate(raw: str) -> str:
    """Plate number as-is, or a VIN (מספר שלדה) resolved to its plate. 404 when
    the chassis number is not in the registry."""
    from src.api.gov_api import is_vin, fetch_plate_by_vin
    if is_vin(raw or ""):
        plate = await fetch_plate_by_vin(raw)
        if not plate:
            raise HTTPException(status_code=404, detail="Vehicle not found")
        return plate
    return _digits(raw)


async def _require_levi(user: dict = Depends(_get_user)) -> dict:
    """Entitled to the Levi Yitzhak feature (admin always; others per levi_enabled / subscriber / public window)."""
    from src.features import levi_open
    if not await levi_open(int(user["id"])):
        raise HTTPException(status_code=403, detail="locked")
    return user


@api.get("/api/levi/status")
async def levi_status(user: dict = Depends(_require_levi)):
    from src import levi
    s = await levi.get_session(int(user["id"]))
    return {
        "logged_in": bool(s and s["token"]),
        "phone": levi.mask_phone(s["phone"]) if s else "",
        "awaiting_code": bool(s and not s["token"]),
    }


@api.post("/api/levi/send-sms")
async def levi_send_sms(body: LeviPhoneBody, user: dict = Depends(_require_levi)):
    from src import levi
    phone = levi.normalize_phone(body.phone)
    if not phone:
        raise HTTPException(status_code=400, detail="מספר הנייד לא תקין (05XXXXXXXX)")
    try:
        await levi.send_sms(int(user["id"]), phone)
    except levi.LeviError as e:
        raise _levi_http_error(e)
    return {"ok": True, "phone": levi.mask_phone(phone)}


@api.post("/api/levi/validate")
async def levi_validate(body: LeviCodeBody, user: dict = Depends(_require_levi)):
    from src import levi
    code = _digits(body.code)
    if not levi.CODE_RE.match(code):
        raise HTTPException(status_code=400, detail="הקוד צריך להיות 6 ספרות")
    try:
        result = await levi.validate_sms(int(user["id"]), code)
    except levi.LeviError as e:
        raise _levi_http_error(e)
    if result == levi.WRONG_CODE:
        raise HTTPException(status_code=400, detail="הקוד שהוזן שגוי")
    if result == levi.EXPIRED:
        raise HTTPException(status_code=400, detail="הקוד פג תוקף — בקש קוד חדש")
    s = await levi.get_session(int(user["id"]))
    return {"ok": True, "phone": levi.mask_phone(s["phone"]) if s else ""}


@api.post("/api/levi/logout")
async def levi_logout_api(user: dict = Depends(_get_user)):
    """Open to everyone: it only erases the caller's own Levi data."""
    from src import levi
    await levi.logout(int(user["id"]))
    return {"ok": True}


@api.post("/api/levi/lookup")
async def levi_lookup_admin(body: LeviPlateBody, user: dict = Depends(_require_admin)):
    """Admin debug tab: summary + the raw upstream answer."""
    from src import levi
    plate = _digits(body.plate)
    if not 5 <= len(plate) <= 8:
        raise HTTPException(status_code=400, detail="מספר רכב צריך להיות 5–8 ספרות")
    try:
        return await levi.lookup_plate(int(user["id"]), plate)
    except levi.LeviAuthError as e:
        raise HTTPException(status_code=401, detail=f"levi_auth: {e}")
    except levi.LeviError as e:
        raise _levi_http_error(e)


@api.get("/api/levi/owners")
async def levi_owners(user: dict = Depends(_require_levi)):
    from src import levi
    try:
        owners = await levi.owner_types(int(user["id"]))
    except levi.LeviAuthError as e:
        raise HTTPException(status_code=401, detail=f"levi_auth: {e}")
    except levi.LeviError as e:
        raise _levi_http_error(e)
    return {"owners": [{"id": o["id"], "name": o["name"]} for o in owners]}


async def _levi_with_comparison(user_id: int, plate: str, price, summary: dict) -> dict:
    from src import pricing
    market = None
    try:
        market = await pricing.market_for_plate(user_id, plate)
    except Exception:
        market = None
    cmp = pricing.compare(price, market)
    return {"summary": summary, "comparison": cmp, "comparison_text": pricing.compare_text(cmp) if cmp else ""}


@api.get("/api/vehicle/{plate}/levi")
async def vehicle_levi(plate: str, user: dict = Depends(_require_levi)):
    from src import levi
    await _ensure_not_maintenance(user)
    plate = await _resolve_plate(plate)
    uid = int(user["id"])
    try:
        res = await levi.lookup_plate(uid, plate)
    except levi.LeviAuthError as e:
        raise HTTPException(status_code=401, detail=f"levi_auth: {e}")
    except levi.LeviError as e:
        raise _levi_http_error(e)
    return await _levi_with_comparison(uid, plate, res["summary"].get("price"), res["summary"])


@api.post("/api/vehicle/{plate}/levi/calc")
async def vehicle_levi_calc(plate: str, body: LeviCalcBody, user: dict = Depends(_require_levi)):
    from src import levi
    await _ensure_not_maintenance(user)
    plate = await _resolve_plate(plate)
    uid = int(user["id"])
    if not 0 <= body.km <= 999_999:
        raise HTTPException(status_code=400, detail="קילומטראז' לא תקין")
    if not 1 <= len(body.owner_ids) <= 20:
        raise HTTPException(status_code=400, detail="מספר ידיים לא תקין")
    try:
        res = await levi.lookup_plate(uid, plate)
        params = levi.calc_params(res["raw"])
        owners = {o["id"]: o["name"] for o in await levi.owner_types(uid)}
        if not params or not owners:
            raise levi.LeviError("לא ניתן לשקלל מחיר לרכב הזה (חסרים נתוני דגם מהשרת)")
        if any(oid not in owners for oid in body.owner_ids):
            raise levi.LeviError("סוג בעלות לא מוכר")
        out = await levi.calc_price(uid, params, body.km, body.owner_ids)
    except levi.LeviAuthError as e:
        raise HTTPException(status_code=401, detail=f"levi_auth: {e}")
    except levi.LeviError as e:
        raise _levi_http_error(e)
    data = await _levi_with_comparison(uid, plate, out["price"], res["summary"])
    data.update(price=out["price"], owner_names=[owners[o] for o in body.owner_ids], km=body.km)
    return data


@api.get("/api/vehicle/{plate}/insurance")
async def vehicle_insurance(plate: str, user: dict = Depends(_get_user)):
    from src import insurance
    from src.features import insurance_open
    if not await insurance_open(int(user["id"])):
        raise HTTPException(status_code=403, detail="locked")
    await _ensure_not_maintenance(user)
    try:
        return await insurance.check_plate(await _resolve_plate(plate))
    except insurance.InsuranceError as e:
        raise HTTPException(status_code=502, detail=str(e))


@api.get("/api/user")
async def get_user_info(user: dict = Depends(_get_user)):
    from src.users import get_user_by_id, is_global_unlimited_active
    from src.db import get_bot_setting, execute
    user_id = int(user["id"])
    from src.users import is_subscriber as _is_subscriber, get_quota_expires
    from src.yad2_watcher import _get_max_for_user
    # Independent reads run concurrently (settings come from the in-memory cache).
    db_user, global_unlimited, is_subscriber, quota_expires, watch_max = await asyncio.gather(
        get_user_by_id(user_id), is_global_unlimited_active(), _is_subscriber(user_id),
        get_quota_expires(user_id), _get_max_for_user(user_id),
    )
    maintenance = (await get_bot_setting("maintenance")) == "1"
    if user_id != ADMIN_ID:
        from src.users import consent_state
        stage = await consent_state(user_id)
        if stage != "ok":
            return {
                "id": user["id"], "first_name": user.get("first_name", ""), "last_name": user.get("last_name", ""),
                "username": user.get("username", ""), "consent_required": True,
                # 'none' = never started the bot / deleted account → must /start; 'pending' = approve in-app
                "consent_stage": stage, "maintenance": maintenance,
                "is_admin": False, "searches_left": 0, "searches_quota": 0,
                "show_market_price": False, "show_pdf_report": False, "show_watch": False, "show_levi": False, "show_insurance": False,
                "bot_username": BOT_USERNAME,
            }
    left = db_user.get("searches_left", 0) if db_user else 0
    quota = db_user.get("searches_quota", 0) if db_user else 0

    global_unlimited_expires = None
    if global_unlimited:
        left = -1
        global_unlimited_end = (await get_bot_setting("global_unlimited_end")) or ""
        if global_unlimited_end:
            global_unlimited_expires = f"{global_unlimited_end}T23:59:59"

    from datetime import date as _date
    _today = str(_date.today())

    async def _check_feature(key_prefix: str) -> bool:
        return await feature_open(user_id, key_prefix, quota=quota, left=left, subscriber=is_subscriber)

    show_market = await _check_feature("yad2_market")
    show_pdf    = await _check_feature("pdf_report")
    show_watch  = await _check_feature("yad2_watch")
    show_levi   = await levi_open(user_id, quota=quota, subscriber=is_subscriber)
    show_insurance = await insurance_open(user_id, quota=quota, subscriber=is_subscriber)

    async def _public_label(key_prefix: str) -> str:
        if (await get_bot_setting(f"{key_prefix}_public")) != "1":
            return ""
        return (await get_bot_setting(f"{key_prefix}_public_label")) or ""

    pdf_public_label   = await _public_label("pdf_report")
    watch_public_label = await _public_label("yad2_watch")
    levi_public_label  = await _public_label("levi")
    insurance_public_label = await _public_label("insurance")

    # The user's subscription plan label (the plan the admin/payment/code granted; "Premium" when unknown)
    from src.users import get_plan_label
    subscription_label = (await get_plan_label(user_id)) if quota == -1 else None
    if quota == -1 and not subscription_label:
        subscription_label = "Premium"

    # The user's OWN plan, independent of any "unlimited for everyone" benefit:
    # kind = admin | premium (time-limited subscription) | permanent | member (subscriber group only) | free
    own_expires = quota_expires
    if user_id == ADMIN_ID:
        plan_kind, plan_name = "admin", "מנהל · גישה מלאה"
    elif quota == -1:
        plan_kind = "premium" if own_expires else "permanent"
        plan_name = f"מסלול {subscription_label}" + ("" if own_expires else " קבוע")
    elif is_subscriber:
        plan_kind, plan_name = "member", "מנוי"
    else:
        plan_kind, plan_name = "free", "מסלול חינמי"
    plan_days_left = None
    if plan_kind == "premium":
        try:
            from datetime import datetime as _dt
            plan_days_left = max(0, (_dt.fromisoformat(own_expires) - _dt.now()).days + 1)
        except Exception:
            plan_days_left = None
    global_label = None
    if global_unlimited:
        global_label = (await get_bot_setting("global_unlimited_label")) or "🎁 הטבה לכולם"
        subscription_label = global_label
        quota_expires = global_unlimited_expires

    return {
        "id": user["id"],
        "first_name": user.get("first_name", ""),
        "last_name": user.get("last_name", ""),
        "username": user.get("username", ""),
        "first_seen": db_user.get("first_seen") if db_user else None,
        "is_admin": user_id == ADMIN_ID,
        "searches_left": left,
        "searches_quota": quota,
        "welcome_premium_days": __import__("src.users", fromlist=["x"]).WELCOME_DAYS,
        "quota_expires": quota_expires,
        "maintenance": maintenance,
        "show_market_price": show_market,
        "show_pdf_report": show_pdf,
        "show_watch": show_watch,
        "show_levi": show_levi,
        "show_insurance": show_insurance,
        "levi_teaser": (not show_levi) and (await get_bot_setting("levi_enabled")) == "1",
        "insurance_teaser": (not show_insurance) and (await get_bot_setting("insurance_enabled")) == "1",
        "pdf_public_label": pdf_public_label,
        "watch_public_label": watch_public_label,
        "levi_public_label": levi_public_label,
        "insurance_public_label": insurance_public_label,
        "watch_max": watch_max,
        "is_subscriber": is_subscriber,
        "subscription_label": subscription_label,
        "global_unlimited_active": global_unlimited,
        "global_unlimited_label": global_label,
        "global_unlimited_expires": global_unlimited_expires,
        "blocked": bool(db_user.get("blocked")) if db_user else False,
        "plan_kind": plan_kind,
        "plan_name": plan_name,
        "plan_expires": own_expires if plan_kind == "premium" else None,
        "plan_days_left": plan_days_left,
    }


@api.post("/api/user/consent")
async def approve_consent(user: dict = Depends(_get_user)):
    """In-app approval of the terms (all four items are ticked client-side and mandatory)."""
    from src.users import consent_state, record_consent
    user_id = int(user["id"])
    if await consent_state(user_id) == "none":
        raise HTTPException(status_code=403, detail="start_required")
    await record_consent(user_id)
    try:
        from src.activity import log as _log
        await _log("consent", "אישר תנאי שימוש ומדיניות פרטיות (מיניאפ)", user_id, user.get("username") or "")
    except Exception:
        pass
    return {"ok": True}


class DeleteAccountBody(BaseModel):
    confirm: str = ""


@api.delete("/api/user/account")
async def delete_my_account(body: DeleteAccountBody, user: dict = Depends(_get_user)):
    """Erase the caller's account and all collected data (privacy policy §18)."""
    user_id = int(user["id"])
    if user_id == ADMIN_ID:
        raise HTTPException(status_code=400, detail="Admin account cannot be deleted")
    if body.confirm != "DELETE":
        raise HTTPException(status_code=400, detail="Confirmation required")
    from src.users import delete_user_data
    await delete_user_data(user_id)
    try:
        from src.activity import log as _log
        # user_id 0: the log must not re-create data tied to the erased account
        await _log("account_deleted", "משתמש מחק את חשבונו ואת כל נתוניו", 0, "")
    except Exception:
        pass
    return {"ok": True}


class PaymentInitRequest(BaseModel):
    package_id: int | None = None
    product_id: int | None = None
    quantity: int = 1
    intent_only: bool = False


@api.post("/api/payment/initiate")
async def initiate_payment(body: PaymentInitRequest, user: dict = Depends(_get_user)):
    from src.db import execute, set_bot_setting, get_bot_setting, next_counter, execute as _dbexec

    if (body.package_id is None) == (body.product_id is None):
        raise HTTPException(status_code=400, detail="Exactly one of package_id or product_id is required")
    from src.users import is_blocked
    if await is_blocked(int(user["id"])):
        raise HTTPException(status_code=403, detail="blocked")

    product_id = None
    delivery_type = None
    product_qty = 1
    if body.product_id is not None:
        from src.products import get_product, available_stock_count
        prod = await get_product(body.product_id)
        if not prod:
            raise HTTPException(status_code=404, detail="Product not found")
        (product_id, name, description, _img, price, delivery_type, delivery_time_note, quantity_stock,
         _order, is_active, availability_status, _features) = prod
        if not is_active:
            raise HTTPException(status_code=400, detail="Product unavailable")
        if availability_status == "coming_soon":
            raise HTTPException(status_code=400, detail="Product not yet available")
        stock = await available_stock_count(product_id, delivery_type)
        if stock <= 0:
            raise HTTPException(status_code=400, detail="Out of stock")
        product_qty = max(1, min(10, body.quantity, stock))
        qty = 1
        total_price = price * product_qty
        total_searches = 0
        qty_label = f"{name} ×{product_qty}" if product_qty > 1 else name
        duration_months = 1
        package_type = "product"
    else:
        from src.packages import get_packages
        pkgs = await get_packages()
        pkg = next((p for p in pkgs if p[0] == body.package_id), None)
        if not pkg:
            raise HTTPException(status_code=404, detail="Package not found")
        pid, label, searches, price, _img, _order = pkg[:6]
        if not price or price <= 0:
            raise HTTPException(status_code=400, detail="Package is not purchasable")
        duration_months = pkg[6] if len(pkg) > 6 else 1
        package_type = pkg[9] if len(pkg) > 9 else "searches"
        # Alert packs: qty = number of extra alerts (max 8)
        max_qty = 8 if package_type == "alerts" else (12 if searches == -1 else 10)
        qty = max(1, min(max_qty, body.quantity))
        total_price = price * qty
        total_searches = -1 if searches == -1 else searches * qty
        qty_label = f"{label} ×{qty}" if qty > 1 else label
        if searches == -1:
            # Premium / unlimited plan: every unit of quantity = one more plan period (months)
            duration_months = max(1, duration_months) * qty
            qty_label = f"{label} · {duration_months} חודשים" if duration_months > 1 else label
    uid = int(user["id"])
    mid_r = await _dbexec("SELECT member_id FROM users WHERE user_id=?", [uid])
    member_id = mid_r.rows[0][0] if mid_r.rows and mid_r.rows[0][0] else uid
    seq = await next_counter("order_sequence")   # atomic: concurrent orders never share a number
    ref = f"{member_id}-{seq:05d}"

    # PayPal.me static link — every order requires manual admin approval
    # (no PayPal Orders API / webhook auto-capture).
    # Only an ACTIVE PayPal payment method (admin → אמצעי תשלום) offers a PayPal link; a disabled
    # or missing one means no PayPal option at all.
    from src.payment_methods import get_payment_methods, is_paypal, with_amount
    paypal_m = next((m for m in await get_payment_methods(active_only=True) if is_paypal(m)), None)
    approval_url = with_amount(paypal_m, total_price) if paypal_m else ""
    paypal_order_id = ""

    init_status = "intent" if body.intent_only else "created"
    await execute(
        "INSERT OR IGNORE INTO pending_payments (ref, phone, searches, price, label, paypal_order_id, duration_months, package_type, product_id, product_quantity) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [ref, str(uid), total_searches, total_price, qty_label, paypal_order_id, duration_months, package_type, product_id, product_qty],
    )
    await execute(
        "INSERT INTO paypal_transactions (ref, paypal_order_id, user_id, amount, currency, label, searches, status, duration_months, package_type, product_id, delivery_type, product_quantity) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [ref, paypal_order_id, uid, total_price, "ILS", qty_label, total_searches, init_status, duration_months, package_type, product_id, delivery_type, product_qty],
    )
    if not body.intent_only:
        try:
            from src.notifier import notify_admin_order
            username = user.get("username", "") or ""
            await notify_admin_order(ref, "created", qty_label, total_price, username, member_id)
        except Exception:
            pass
    return {"ref": ref, "approval_url": approval_url, "label": qty_label, "price": total_price, "searches": total_searches}


@api.post("/api/payment/promote")
async def promote_payment(body: dict, user: dict = Depends(_get_user)):
    """Promote an 'intent' order to 'created' and notify admin. Called fire-and-forget on PayPal button click."""
    from src.db import execute as _dbexec
    ref = body.get("ref", "")
    if not ref:
        raise HTTPException(status_code=400, detail="ref required")
    uid = int(user["id"])
    r = await _dbexec(
        "SELECT pt.label, pt.amount, pt.status, u.username, u.member_id "
        "FROM paypal_transactions pt JOIN users u ON u.user_id=pt.user_id "
        "WHERE pt.ref=? AND pt.user_id=?",
        [ref, uid],
    )
    if not r.rows:
        raise HTTPException(status_code=404, detail="Order not found")
    label, amount, status, username, member_id = r.rows[0]
    if status not in ("intent",):
        return {"ok": True}  # already promoted
    await _dbexec(
        "UPDATE paypal_transactions SET status='created', updated_at=datetime('now') WHERE ref=? AND user_id=?",
        [ref, uid],
    )
    try:
        from src.notifier import notify_admin_order
        await notify_admin_order(ref, "created", label, amount, username or "", member_id)
    except Exception:
        pass
    return {"ok": True}


# ── Crypto payments (Binance Pay / USDT TRC20, detected automatically — see src/crypto_pay.py) ──────────
@api.get("/api/payment/crypto/options")
async def crypto_options(user: dict = Depends(_get_user)):
    from src.crypto_pay import get_config
    cfg = await get_config()
    return {
        "binance_pay": cfg["binance_pay"]["enabled"], "usdt_trc20": cfg["usdt_trc20"]["enabled"],
        "binance_pay_name": cfg["binance_pay"]["name"], "binance_pay_logo": cfg["binance_pay"]["logo"],
        "usdt_trc20_name": cfg["usdt_trc20"]["name"], "usdt_trc20_logo": cfg["usdt_trc20"]["logo"],
        "fx_rate": cfg["fx_rate"], "expiry_minutes": cfg["expiry_minutes"],
    }


class CryptoStartBody(BaseModel):
    ref: str
    method: str   # BINANCE_PAY | USDT_TRC20


@api.post("/api/payment/crypto/start")
async def crypto_start(body: CryptoStartBody, user: dict = Depends(_get_user)):
    from src.crypto_pay import start_payment, CryptoError
    from src.users import is_blocked
    uid = int(user["id"])
    if await is_blocked(uid):
        raise HTTPException(status_code=403, detail="blocked")
    try:
        return await start_payment(uid, body.ref, body.method)
    except CryptoError as e:
        raise HTTPException(status_code=400, detail=e.code)


class CryptoVerifyBody(BaseModel):
    ref: str
    tx_id: str


@api.post("/api/payment/crypto/verify")
async def crypto_verify(body: CryptoVerifyBody, user: dict = Depends(_get_user)):
    """The buyer pasted the transaction id (Binance Pay order/transaction id, or the TRC20 tx hash): verify it and,
    when valid, approve the order automatically. Always 200 with {ok, error?} so the UI can explain what is wrong."""
    from src.crypto_pay import verify_payment
    return await verify_payment(int(user["id"]), body.ref, body.tx_id)


@api.get("/api/payment/crypto/{ref}")
async def crypto_status(ref: str, user: dict = Depends(_get_user)):
    from src.crypto_pay import get_payment_status
    st = await get_payment_status(int(user["id"]), ref)
    if st is None:
        raise HTTPException(status_code=404, detail="not_found")
    return st


@api.get("/api/admin/crypto/payments")
async def admin_crypto_payments(_: dict = Depends(_require_admin)):
    from src.crypto_pay import list_recent, get_config
    cfg = await get_config()
    return {"payments": await list_recent(60), "config": {
        "binance_api_configured": cfg["binance_api_configured"],
        "binance_pay": cfg["binance_pay"]["enabled"], "usdt_trc20": cfg["usdt_trc20"]["enabled"]}}


@api.get("/api/payment/cancel/{ref}")
async def payment_cancel(ref: str):
    """Legacy return link. It must NOT change anything: it is unauthenticated and order refs are
    predictable, so anyone could otherwise cancel another user's order. Just send the user back to Telegram."""
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url=f"https://t.me/{BOT_USERNAME}", status_code=302)


async def _order_notify(ref: str, status: str, label: str = "", amount=None) -> None:
    """Lookup user info and send admin order notification."""
    try:
        from src.notifier import notify_admin_order
        from src.db import execute as _dbexec
        r = await _dbexec(
            "SELECT pt.user_id, pt.label, pt.amount, u.username, u.member_id "
            "FROM paypal_transactions pt LEFT JOIN users u ON u.user_id=pt.user_id "
            "WHERE pt.ref=?", [ref]
        )
        if r.rows:
            uid, lbl, amt, username, member_id = r.rows[0]
            await notify_admin_order(ref, status, label or lbl, amount if amount is not None else amt,
                                     username or "", member_id)
    except Exception:
        pass


async def _grant_payment(
    user_id: int, searches: int, label: str, duration_months: int, package_type: str,
    ref: str = "", product_id: int | None = None, product_quantity: int = 1,
) -> str:
    """Apply the reward for an approved payment based on package_type.
    Returns 'completed' or 'pending_delivery' (only 'product'+manual-delivery,
    or an auto-delivery product that raced out of stock, can return the latter)."""
    from src.db import execute
    if package_type == "alerts":
        # Add watches quota: current + quantity (capped at 10)
        r = await execute("SELECT COALESCE(watch_quota, NULL) FROM users WHERE user_id=?", [user_id])
        from src.yad2_watcher import _get_max_for_user
        current_max = await _get_max_for_user(user_id)
        new_max = min(10, current_max + searches)
        await execute("UPDATE users SET watch_quota=? WHERE user_id=?", [new_max, user_id])
        return "completed"
    elif package_type == "product":
        from src.products import get_product, claim_stock_unit, decrement_manual_stock
        prod = await get_product(product_id) if product_id is not None else None
        if not prod or product_id is None:
            # Product deleted after purchase — degrade gracefully; admin must handle manually.
            return "pending_delivery"
        delivery_type = prod[5]
        qty = max(1, product_quantity)
        if delivery_type == "auto":
            claimed: list[str] = []
            for _ in range(qty):
                content = await claim_stock_unit(product_id, ref)
                if not content:
                    break
                claimed.append(content)
            if claimed:
                combined = "\n\n".join(claimed)
                await execute("UPDATE paypal_transactions SET delivery_content=? WHERE ref=?", [combined, ref])
                try:
                    from src.notifier import notify_user_product_delivered
                    for content in claimed:
                        await notify_user_product_delivered(user_id, label, ref, content)
                except Exception:
                    pass
                if len(claimed) < qty:
                    # Partial fulfillment — remaining units go through manual delivery.
                    try:
                        from src.notifier import notify_admin_product_delivery_needed
                        await notify_admin_product_delivery_needed(
                            ref, user_id, f"{label} (נותרו {qty - len(claimed)} יחידות למשלוח ידני)",
                        )
                    except Exception:
                        pass
                    try:
                        from src.notifier import notify_admin_order_delivered
                        price = prod[4]
                        uname_r = await execute("SELECT COALESCE(username,'') FROM users WHERE user_id=?", [user_id])
                        username = uname_r.rows[0][0] if uname_r.rows else ""
                        await notify_admin_order_delivered(ref, user_id, username, label, price, combined, auto=True)
                    except Exception:
                        pass
                    return "pending_delivery"
                try:
                    from src.notifier import notify_admin_order_delivered
                    price = prod[4]
                    uname_r = await execute("SELECT COALESCE(username,'') FROM users WHERE user_id=?", [user_id])
                    username = uname_r.rows[0][0] if uname_r.rows else ""
                    await notify_admin_order_delivered(ref, user_id, username, label, price, combined, auto=True)
                except Exception:
                    pass
                return "completed"
            # Race: stock ran out between purchase and grant — fall back to manual delivery.
            try:
                from src.notifier import notify_admin_product_delivery_needed
                await notify_admin_product_delivery_needed(ref, user_id, label)
            except Exception:
                pass
            return "pending_delivery"
        else:
            for _ in range(qty):
                await decrement_manual_stock(product_id)
            try:
                from src.notifier import notify_admin_product_delivery_needed
                await notify_admin_product_delivery_needed(ref, user_id, label)
            except Exception:
                pass
            return "pending_delivery"
    else:
        from src.users import admin_grant, add_to_subscribers
        # No search counter any more: a paid plan is always time-based (legacy "N searches" packs count as months).
        await admin_grant(0, user_id, -1 if searches != -2 else -2, duration_months=max(1, duration_months))
        await add_to_subscribers(user_id)
        return "completed"


# ── User history ─────────────────────────────────────────────────────────────
@api.get("/api/user/orders")
async def get_user_orders(user: dict = Depends(_get_user)):
    from src.db import execute as _dbexec
    uid = int(user["id"])
    r = await _dbexec(
        "SELECT id, ref, amount, currency, label, searches, status, created_at, "
        "COALESCE(package_type,'searches'), product_id, delivery_type, COALESCE(delivery_content,'') "
        "FROM paypal_transactions WHERE user_id=? AND status != 'intent' ORDER BY created_at DESC LIMIT 50",
        [uid],
    )
    orders = []
    for row in r.rows:
        orders.append({
            "id": row[0], "ref": row[1], "amount": row[2], "currency": row[3],
            "label": row[4], "searches": row[5], "status": row[6], "created_at": row[7],
            "package_type": row[8], "product_id": row[9], "delivery_type": row[10], "delivery_content": row[11],
        })
    return orders


@api.get("/api/user/history")
async def get_user_history(user: dict = Depends(_get_user)):
    """Search history. Make/model/year/color are stored with each lookup, so the list needs no registry
    calls; older entries without them are filled in lazily (one light request each) and saved."""
    import asyncio
    from src.users import get_history_with_details, backfill_history_details
    from src.api.gov_api import fetch_vehicle_summary
    from src.cache import cache
    from src import yad2 as _yad2
    uid = int(user["id"])
    items = await get_history_with_details(uid, limit=20)

    async def fill(item: dict) -> None:
        if item["make"] or item["model"]:
            return
        rec = cache.get(item["plate"])
        if rec is not None:
            from src.users import vehicle_summary
            det = vehicle_summary(rec)
        else:
            det = await fetch_vehicle_summary(item["plate"])
        if det and (det["make"] or det["model"]):
            item.update(det)
            await backfill_history_details(uid, item["plate"], det)

    missing = [it for it in items if not (it["make"] or it["model"])]
    if missing:
        await asyncio.gather(*(fill(it) for it in missing), return_exceptions=True)
    for it in items:
        it["yad2"] = _yad2.build_url({"tozeret_nm": it["make"], "kinuy_mishari": it["model"], "shnat_yitzur": it["year"]}) if it["make"] else ""
    return items


# ── Vehicle report ───────────────────────────────────────────────────────────
@api.get("/api/vehicle/{plate}")
async def get_vehicle(plate: str, user: dict = Depends(_get_user)):
    from src.api.gov_api import fetch_vehicle_data, GovUnavailable
    from src.cache import cache
    from src.users import is_allowed, increment_search
    await _ensure_not_maintenance(user)
    plate = await _resolve_plate(plate)

    uid      = int(user["id"])
    username = user.get("username") or ""
    fullname = user.get("first_name", "") + " " + user.get("last_name", "")

    t0 = time.monotonic()   # per-stage timing → one INFO line, to see where a slow lookup spends its time
    allowed, _ = await is_allowed(uid, username, fullname.strip())
    t_user = time.monotonic() - t0
    if not allowed:
        raise HTTPException(status_code=403, detail="quota_exceeded")

    record = cache.get(plate)
    t_gov = 0.0
    if record is None:
        t1 = time.monotonic()
        try:
            record = await fetch_vehicle_data(plate)
        except GovUnavailable:
            # Registry unreachable: report it as a server problem, not "not found".
            raise HTTPException(status_code=502, detail="registry_unavailable")
        finally:
            t_gov = time.monotonic() - t1
        if record:
            cache.set(plate, record)
    if not record:
        raise HTTPException(status_code=404, detail="Vehicle not found")

    async def _log_search():
        try:
            from src.activity import log as _log
            await _log("search", f"חיפוש לוחית {plate}", uid, username)
        except Exception:
            pass

    # Independent writes: overlap their Turso round-trips.
    from src.users import vehicle_summary
    t2 = time.monotonic()
    await asyncio.gather(increment_search(uid, plate, vehicle_summary(record)), _log_search())
    import logging
    logging.getLogger("api.vehicle").info(
        "vehicle lookup %s: user/quota=%.1fs registry=%.1fs db-writes=%.1fs total=%.1fs",
        plate, t_user, t_gov, time.monotonic() - t2, time.monotonic() - t0,
    )
    try:
        from src.costs import running_costs
        record = {**record, "_costs": running_costs(record)}
    except Exception:
        pass
    return JSONResponse(content=record, headers={"Cache-Control": "no-store"})


@api.get("/api/vehicle/{plate}/sale-ad")
async def vehicle_sale_ad(plate: str, user: dict = Depends(_get_user)):
    """Ready-to-paste sale ad. Recommended price only for market-visible users."""
    from src.api.gov_api import fetch_vehicle_data, GovUnavailable
    from src.cache import cache
    plate = await _resolve_plate(plate)
    record = cache.get(plate)
    if record is None:
        try:
            record = await fetch_vehicle_data(plate)
        except GovUnavailable:
            raise HTTPException(status_code=502, detail="registry_unavailable")
        if record:
            cache.set(plate, record)
    if not record:
        raise HTTPException(status_code=404, detail="Vehicle not found")
    price = None
    try:
        from src.features import market_visible
        if await market_visible(int(user["id"])):
            from src.pricing import market_for_record
            market = await market_for_record(record)
            if market and market.get("median"):
                price = int(market["median"])
    except Exception:
        price = None
    from src.costs import sale_ad
    return {"ad": sale_ad(record, price), "recommended_price": price}


@api.get("/api/vehicle/{plate}/compare/{other}")
async def compare_vehicles(plate: str, other: str, user: dict = Depends(_get_user)):
    """Open to every user (not premium): side-by-side table of two vehicles. `plate` is the report the user is
    viewing (already paid for); comparing costs one search for `other` (none when unlimited)."""
    from src.api.gov_api import fetch_vehicle_data, GovUnavailable
    from src.cache import cache
    from src.users import is_allowed, increment_search
    from src.formatter import _compare_rows, _compare_title
    await _ensure_not_maintenance(user)
    plate = await _resolve_plate(plate)
    other = await _resolve_plate(other)
    if plate == other:
        raise HTTPException(status_code=400, detail="same_plate")
    uid = int(user["id"])
    allowed, left = await is_allowed(uid, user.get("username") or "", (user.get("first_name", "") + " " + user.get("last_name", "")).strip())
    if not allowed:
        raise HTTPException(status_code=403, detail="quota_exceeded")

    async def record_for(p: str):
        rec = cache.get(p)
        if rec is None:
            rec = await fetch_vehicle_data(p)
            if rec:
                cache.set(p, rec)
        return rec

    try:
        rec_a, rec_b = await asyncio.gather(record_for(plate), record_for(other))
    except GovUnavailable:
        raise HTTPException(status_code=502, detail="registry_unavailable")
    if not rec_a or not rec_b:
        raise HTTPException(status_code=404, detail="not_found")
    from src.users import vehicle_summary
    await increment_search(uid, other, vehicle_summary(rec_b))
    return JSONResponse(
        content={
            "a": {"plate": plate, "title": _compare_title(rec_a)},
            "b": {"plate": other, "title": _compare_title(rec_b)},
            "rows": [{"label": k, "a": x, "b": y} for k, x, y in _compare_rows(rec_a, rec_b)],
        },
        headers={"Cache-Control": "no-store"},
    )


@api.get("/api/vehicle/{plate}/pdf")
async def get_vehicle_pdf(plate: str, user: dict = Depends(_get_user)):
    from src.db import get_bot_setting
    await _ensure_not_maintenance(user)
    import asyncio as _asyncio
    plate = await _resolve_plate(plate)
    user_id = int(user["id"])

    if not await feature_open(user_id, "pdf_report"):
        raise HTTPException(status_code=403, detail="PDF report requires subscription")

    from src.api.gov_api import fetch_vehicle_data
    from src.cache import cache
    record = cache.get(plate)
    if record is None:
        record = await fetch_vehicle_data(plate)
        if record:
            cache.set(plate, record)
    if not record:
        raise HTTPException(status_code=404, detail="Vehicle not found")

    from src.pdf_report import generate_pdf
    from src.db import get_vehicle_note as _get_note
    try:
        note = await _get_note(user_id, plate)
    except Exception:
        note = ""
    from src.pricing import premium_extras
    try:
        extras = await premium_extras(user_id, plate, record)
    except Exception:
        extras = None
    pdf_bytes = await _asyncio.to_thread(
        generate_pdf, record,
        tg_link=f"t.me/{BOT_USERNAME}",
        wa_link="",
        logo_path=os.environ.get("LOGO_PATH", ""),
        cover_path=os.environ.get("COVER_PATH", ""),
        channel="telegram",
        notes=note,
        extras=extras,
    )

    from src.notifier import send_user_document
    sent = await send_user_document(
        user_id, pdf_bytes,
        filename=f"car_{plate}.pdf",
        caption=f"📄 דוח רכב {plate}",
    )
    if not sent:
        raise HTTPException(status_code=500, detail="Failed to send PDF")
    return {"ok": True, "sent_to_chat": True}


class NoteBody(BaseModel):
    note: str = ""


@api.get("/api/notes/{plate}")
async def get_note(plate: str, user: dict = Depends(_get_user)):
    from src.db import get_vehicle_note
    plate = plate.replace("-", "").replace(" ", "")
    note = await get_vehicle_note(int(user["id"]), plate)
    return {"note": note}


@api.post("/api/notes/{plate}")
async def save_note(plate: str, body: NoteBody, user: dict = Depends(_get_user)):
    from src.db import save_vehicle_note
    plate = plate.replace("-", "").replace(" ", "")
    await save_vehicle_note(int(user["id"]), plate, body.note)
    return {"ok": True}


# ── Garage ("רכבים שקניתי") ──────────────────────────────────────────────────
class GarageAddBody(BaseModel):
    plate: str | int
    purchase_price: float
    purchase_km: int | None = None
    notes: str = ""
    vehicle_data: dict


class GarageSellBody(BaseModel):
    sale_price: float


class GarageUpdateBody(BaseModel):
    purchase_price: float | None = None
    purchase_km: int | None = None
    expenses: float | None = None
    sale_price: float | None = None
    notes: str | None = None


class GarageExpenseBody(BaseModel):
    description: str = ""
    amount: float


@api.get("/api/user/garage")
async def list_garage(user: dict = Depends(_get_user)):
    from src.garage import get_owned_vehicles
    return await get_owned_vehicles(int(user["id"]))


@api.get("/api/user/garage/check/{plate}")
async def check_garage(plate: str, user: dict = Depends(_get_user)):
    from src.garage import get_active_owned_vehicle
    plate = plate.replace("-", "").replace(" ", "")
    entry = await get_active_owned_vehicle(int(user["id"]), plate)
    return entry or {}


@api.post("/api/user/garage")
async def add_garage(body: GarageAddBody, user: dict = Depends(_get_user)):
    from src.garage import add_owned_vehicle, get_active_owned_vehicle
    uid = int(user["id"])
    plate = str(body.plate).replace("-", "").replace(" ", "")
    if await get_active_owned_vehicle(uid, plate):
        raise HTTPException(status_code=400, detail="already_owned")
    try:
        owned_id = await add_owned_vehicle(
            uid, plate, body.vehicle_data, body.purchase_price, body.purchase_km, body.notes,
        )
    except Exception:
        # Closes the race window between the check above and the insert:
        # two concurrent requests for the same plate can both pass the
        # check, but the unique index on (user_id, plate) WHERE status='owned'
        # lets only one insert succeed.
        if await get_active_owned_vehicle(uid, plate):
            raise HTTPException(status_code=400, detail="already_owned")
        raise
    return {"id": owned_id}


@api.post("/api/user/garage/{owned_id}/sell")
async def sell_garage(owned_id: int, body: GarageSellBody, user: dict = Depends(_get_user)):
    from src.garage import get_owned_vehicle, mark_sold
    uid = int(user["id"])
    record = await get_owned_vehicle(owned_id, uid)
    if not record:
        raise HTTPException(status_code=404, detail="not_found")
    if record["status"] != "owned":
        raise HTTPException(status_code=400, detail="already_sold")
    await mark_sold(owned_id, uid, body.sale_price)
    return {"ok": True}


@api.patch("/api/user/garage/{owned_id}")
async def update_garage(owned_id: int, body: GarageUpdateBody, user: dict = Depends(_get_user)):
    from src.garage import get_owned_vehicle, update_owned_vehicle
    uid = int(user["id"])
    record = await get_owned_vehicle(owned_id, uid)
    if not record:
        raise HTTPException(status_code=404, detail="not_found")
    if body.sale_price is not None and record["status"] != "sold":
        raise HTTPException(status_code=400, detail="not_sold")
    await update_owned_vehicle(
        owned_id, uid,
        purchase_price=body.purchase_price, purchase_km=body.purchase_km,
        expenses=body.expenses, sale_price=body.sale_price, notes=body.notes,
    )
    return await get_owned_vehicle(owned_id, uid)


@api.delete("/api/user/garage/{owned_id}")
async def delete_garage(owned_id: int, user: dict = Depends(_get_user)):
    from src.garage import get_owned_vehicle, delete_owned_vehicle
    uid = int(user["id"])
    if not await get_owned_vehicle(owned_id, uid):
        raise HTTPException(status_code=404, detail="not_found")
    await delete_owned_vehicle(owned_id, uid)
    return {"ok": True}


@api.post("/api/user/garage/{owned_id}/expenses")
async def add_garage_expense(owned_id: int, body: GarageExpenseBody, user: dict = Depends(_get_user)):
    from src.garage import get_owned_vehicle, add_expense_item
    uid = int(user["id"])
    if not await get_owned_vehicle(owned_id, uid):
        raise HTTPException(status_code=404, detail="not_found")
    await add_expense_item(owned_id, body.description, body.amount)
    return await get_owned_vehicle(owned_id, uid)


@api.delete("/api/user/garage/{owned_id}/expenses/{expense_id}")
async def delete_garage_expense(owned_id: int, expense_id: int, user: dict = Depends(_get_user)):
    from src.garage import get_owned_vehicle, delete_expense_item
    uid = int(user["id"])
    if not await get_owned_vehicle(owned_id, uid):
        raise HTTPException(status_code=404, detail="not_found")
    await delete_expense_item(expense_id, owned_id)
    return await get_owned_vehicle(owned_id, uid)


# ── Admin ────────────────────────────────────────────────────────────────────
@api.get("/api/admin/stats")
async def admin_stats_api(_: dict = Depends(_require_admin)):
    from src.users import admin_stats
    return await admin_stats()


@api.get("/api/admin/users")
async def admin_users_api(_: dict = Depends(_require_admin)):
    from src.users import get_all_users
    return await get_all_users()


@api.get("/api/admin/settings")
async def admin_get_settings(_: dict = Depends(_require_admin)):
    from src.db import get_bot_setting
    import src.users as _u
    return {
        "maintenance":         (await get_bot_setting("maintenance")) == "1",
        "rich_messages_enabled": (await get_bot_setting("rich_messages_enabled")) == "1",
        "test_reminders_enabled": (await get_bot_setting("test_reminders_enabled")) == "1",
        "test_reminders_garage_sync": (await get_bot_setting("test_reminders_garage_sync")) == "1",
        "mirror_enabled": (await get_bot_setting("mirror_enabled")) == "1",
        "mirror_miniapp": (await get_bot_setting("mirror_miniapp")) != "0",
        "mirror_bound": bool(await get_bot_setting("mirror_chat_id")),
        "welcome_premium_days": _u.WELCOME_DAYS,
        "welcome_plan_id":     _u.WELCOME_PLAN_ID,
        "promo_plan_id":       _u.PROMO_PLAN_ID,
        "referral_plan_id":    int((await get_bot_setting("referral_plan_id")) or 0),
        "crypto_binance_enabled":  (await get_bot_setting("crypto_binance_enabled")) == "1",
        "crypto_binance_id":       (await get_bot_setting("crypto_binance_id")) or "",
        "crypto_binance_name":     (await get_bot_setting("crypto_binance_name")) or "",
        "crypto_binance_logo":     (await get_bot_setting("crypto_binance_logo")) or "",
        "crypto_trc20_name":       (await get_bot_setting("crypto_trc20_name")) or "",
        "crypto_trc20_logo":       (await get_bot_setting("crypto_trc20_logo")) or "",
        "crypto_trc20_enabled":    (await get_bot_setting("crypto_trc20_enabled")) == "1",
        "crypto_trc20_address":    (await get_bot_setting("crypto_trc20_address")) or "",
        "crypto_fx_rate":          float((await get_bot_setting("crypto_fx_rate")) or 3.6),
        "crypto_expiry_minutes":   int((await get_bot_setting("crypto_expiry_minutes")) or 30),
        "crypto_binance_api_configured": bool(os.environ.get("BINANCE_API_KEY") and os.environ.get("BINANCE_API_SECRET")),
        "referral_bonus_premium_days": int((await get_bot_setting("referral_bonus_premium_days")) or "0"),
        "promo_searches":      _u.PROMO_SEARCHES,
        "promo_start":         _u.PROMO_START,
        "promo_end":           _u.PROMO_END,
        "promo_duration_days": _u.PROMO_DURATION_DAYS,
        "promo_is_subscriber": _u.PROMO_IS_SUBSCRIBER,
        "promo_label":         _u.PROMO_LABEL,
        "global_unlimited_enabled": (await get_bot_setting("global_unlimited_enabled")) == "1",
        "global_unlimited_start":   (await get_bot_setting("global_unlimited_start")) or "",
        "global_unlimited_end":     (await get_bot_setting("global_unlimited_end"))   or "",
        "global_unlimited_label":   (await get_bot_setting("global_unlimited_label")) or "",
        "yad2_market_enabled":       (await get_bot_setting("yad2_market_enabled")) == "1",
        "yad2_market_groups":        json.loads((await get_bot_setting("yad2_market_groups")) or "[]"),
        "yad2_market_public":        (await get_bot_setting("yad2_market_public")) == "1",
        "yad2_market_public_start":  (await get_bot_setting("yad2_market_public_start")) or "",
        "yad2_market_public_end":    (await get_bot_setting("yad2_market_public_end"))   or "",
        "yad2_market_public_label":  (await get_bot_setting("yad2_market_public_label")) or "",
        "yad2_watch_enabled":        (await get_bot_setting("yad2_watch_enabled")) == "1",
        "yad2_watch_groups":         json.loads((await get_bot_setting("yad2_watch_groups")) or "[]"),
        "yad2_watch_public":         (await get_bot_setting("yad2_watch_public")) == "1",
        "yad2_watch_public_start":   (await get_bot_setting("yad2_watch_public_start")) or "",
        "yad2_watch_public_end":     (await get_bot_setting("yad2_watch_public_end"))   or "",
        "yad2_watch_public_label":   (await get_bot_setting("yad2_watch_public_label")) or "",
        "yad2_watch_max":            int((await get_bot_setting("yad2_watch_max")) or "2"),
        "pdf_report_enabled":        (await get_bot_setting("pdf_report_enabled")) == "1",
        "pdf_report_groups":         json.loads((await get_bot_setting("pdf_report_groups")) or "[]"),
        "pdf_report_public":         (await get_bot_setting("pdf_report_public")) == "1",
        "pdf_report_public_start":   (await get_bot_setting("pdf_report_public_start")) or "",
        "pdf_report_public_end":     (await get_bot_setting("pdf_report_public_end"))   or "",
        "pdf_report_public_label":   (await get_bot_setting("pdf_report_public_label")) or "",
        "levi_enabled":              (await get_bot_setting("levi_enabled")) == "1",
        "levi_public":               (await get_bot_setting("levi_public")) == "1",
        "levi_public_start":         (await get_bot_setting("levi_public_start")) or "",
        "levi_public_end":           (await get_bot_setting("levi_public_end"))   or "",
        "levi_public_label":         (await get_bot_setting("levi_public_label")) or "",
        "insurance_enabled":         (await get_bot_setting("insurance_enabled")) == "1",
        "insurance_public":          (await get_bot_setting("insurance_public")) == "1",
        "insurance_public_start":    (await get_bot_setting("insurance_public_start")) or "",
        "insurance_public_end":      (await get_bot_setting("insurance_public_end"))   or "",
        "insurance_public_label":    (await get_bot_setting("insurance_public_label")) or "",
    }


class SettingsUpdate(BaseModel):
    maintenance:         bool         | None = None
    rich_messages_enabled: bool       | None = None
    test_reminders_enabled: bool      | None = None
    test_reminders_garage_sync: bool  | None = None
    mirror_enabled: bool              | None = None
    mirror_miniapp: bool              | None = None
    welcome_premium_days: int         | None = None
    welcome_plan_id:     int          | None = None
    promo_plan_id:       int          | None = None
    referral_plan_id:    int          | None = None
    crypto_binance_name:    str        | None = None
    crypto_binance_logo:    str        | None = None
    crypto_trc20_name:      str        | None = None
    crypto_trc20_logo:      str        | None = None
    crypto_binance_enabled: bool       | None = None
    crypto_binance_id:      str        | None = None
    crypto_trc20_enabled:   bool       | None = None
    crypto_trc20_address:   str        | None = None
    crypto_fx_rate:         float      | None = None
    crypto_expiry_minutes:  int        | None = None
    referral_bonus_premium_days: int  | None = None
    promo_searches:      int          | None = None
    promo_start:         str          | None = None
    promo_end:           str          | None = None
    promo_duration_days: int          | None = None
    promo_is_subscriber: bool         | None = None
    promo_label:         str          | None = None
    global_unlimited_enabled: bool         | None = None
    global_unlimited_start:   str          | None = None
    global_unlimited_end:     str          | None = None
    global_unlimited_label:   str          | None = None
    yad2_market_enabled:       bool         | None = None
    yad2_market_groups:        Optional[list]      = None
    yad2_market_public:        bool         | None = None
    yad2_market_public_start:  str          | None = None
    yad2_market_public_end:    str          | None = None
    yad2_market_public_label:  str          | None = None
    yad2_watch_enabled:        bool         | None = None
    yad2_watch_max:            int          | None = None
    yad2_watch_groups:         Optional[list]      = None
    yad2_watch_public:         bool         | None = None
    yad2_watch_public_start:   str          | None = None
    yad2_watch_public_end:     str          | None = None
    yad2_watch_public_label:   str          | None = None
    pdf_report_enabled:        bool         | None = None
    pdf_report_groups:         Optional[list]      = None
    pdf_report_public:         bool         | None = None
    pdf_report_public_start:   str          | None = None
    pdf_report_public_end:     str          | None = None
    pdf_report_public_label:   str          | None = None
    levi_enabled:              bool         | None = None
    levi_public:               bool         | None = None
    levi_public_start:         str          | None = None
    levi_public_end:           str          | None = None
    levi_public_label:         str          | None = None
    insurance_enabled:         bool         | None = None
    insurance_public:          bool         | None = None
    insurance_public_start:    str          | None = None
    insurance_public_end:      str          | None = None
    insurance_public_label:    str          | None = None


@api.post("/api/admin/settings")
async def admin_update_settings(body: SettingsUpdate, _: dict = Depends(_require_admin)):
    from src.db import set_bot_setting, get_bot_setting
    import src.users as _u
    if body.maintenance is not None:
        await set_bot_setting("maintenance", "1" if body.maintenance else "0")
    if body.rich_messages_enabled is not None:
        await set_bot_setting("rich_messages_enabled", "1" if body.rich_messages_enabled else "0")
    if body.test_reminders_enabled is not None:
        await set_bot_setting("test_reminders_enabled", "1" if body.test_reminders_enabled else "0")
    if body.mirror_miniapp is not None:
        await set_bot_setting("mirror_miniapp", "1" if body.mirror_miniapp else "0")
        from src import mirror
        mirror.invalidate()
    if body.mirror_enabled is not None:
        await set_bot_setting("mirror_enabled", "1" if body.mirror_enabled else "0")
        from src import mirror
        mirror.invalidate()
    if body.test_reminders_garage_sync is not None:
        await set_bot_setting("test_reminders_garage_sync", "1" if body.test_reminders_garage_sync else "0")
    if body.welcome_premium_days is not None:
        _u.WELCOME_DAYS = max(0, min(365, body.welcome_premium_days))
        await set_bot_setting("welcome_premium_days", str(_u.WELCOME_DAYS))
    if body.welcome_plan_id is not None:
        _u.WELCOME_PLAN_ID = max(0, body.welcome_plan_id)
        await set_bot_setting("welcome_plan_id", str(_u.WELCOME_PLAN_ID))
    if body.promo_plan_id is not None:
        _u.PROMO_PLAN_ID = max(0, body.promo_plan_id)
        await set_bot_setting("promo_plan_id", str(_u.PROMO_PLAN_ID))
    for _k in ("crypto_binance_enabled", "crypto_trc20_enabled"):
        _v = getattr(body, _k)
        if _v is not None:
            await set_bot_setting(_k, "1" if _v else "0")
    for _k in ("crypto_binance_name", "crypto_binance_logo", "crypto_trc20_name", "crypto_trc20_logo"):
        _v = getattr(body, _k)
        if _v is not None:
            await set_bot_setting(_k, _v.strip()[:300])
    if body.crypto_binance_id is not None:
        await set_bot_setting("crypto_binance_id", body.crypto_binance_id.strip()[:40])
    if body.crypto_trc20_address is not None:
        from src.crypto_pay import valid_trc20_address
        _addr = body.crypto_trc20_address.strip()
        if _addr and not valid_trc20_address(_addr):
            raise HTTPException(status_code=400, detail="invalid_trc20_address")
        await set_bot_setting("crypto_trc20_address", _addr)
    if body.crypto_fx_rate is not None:
        if not (0.5 <= body.crypto_fx_rate <= 20):
            raise HTTPException(status_code=400, detail="invalid_fx_rate")
        await set_bot_setting("crypto_fx_rate", str(round(body.crypto_fx_rate, 4)))
    if body.crypto_expiry_minutes is not None:
        await set_bot_setting("crypto_expiry_minutes", str(max(5, min(240, body.crypto_expiry_minutes))))
    if body.referral_plan_id is not None:
        await set_bot_setting("referral_plan_id", str(max(0, body.referral_plan_id)))
    if body.referral_bonus_premium_days is not None:
        await set_bot_setting("referral_bonus_premium_days", str(max(0, min(365, int(body.referral_bonus_premium_days)))))
    if body.promo_searches is not None:
        _u.PROMO_SEARCHES = body.promo_searches
        await set_bot_setting("promo_searches", str(_u.PROMO_SEARCHES))
    if body.promo_start is not None:
        _u.PROMO_START = body.promo_start.strip()
        await set_bot_setting("promo_start", _u.PROMO_START)
    if body.promo_end is not None:
        _u.PROMO_END = body.promo_end.strip()
        await set_bot_setting("promo_end", _u.PROMO_END)
    if body.promo_duration_days is not None:
        _u.PROMO_DURATION_DAYS = max(0, body.promo_duration_days)
        await set_bot_setting("promo_duration_days", str(_u.PROMO_DURATION_DAYS))
    if body.promo_is_subscriber is not None:
        _u.PROMO_IS_SUBSCRIBER = body.promo_is_subscriber
        await set_bot_setting("promo_is_subscriber", "1" if _u.PROMO_IS_SUBSCRIBER else "0")
    if body.promo_label is not None:
        _u.PROMO_LABEL = body.promo_label.strip()
        await set_bot_setting("promo_label", _u.PROMO_LABEL)
    global_unlimited_transitioned = None  # None = no change, else True/False = new state
    if body.global_unlimited_enabled is not None:
        was_enabled = (await get_bot_setting("global_unlimited_enabled")) == "1"
        await set_bot_setting("global_unlimited_enabled", "1" if body.global_unlimited_enabled else "0")
        from src.users import add_all_to_vip, clear_vip_group
        if body.global_unlimited_enabled:
            await add_all_to_vip()
        else:
            await clear_vip_group()
        if was_enabled != body.global_unlimited_enabled:
            global_unlimited_transitioned = body.global_unlimited_enabled
        try:
            from src.activity import log as _log
            await _log(
                "grant",
                "🎁 הטבת \"ללא הגבלה לכולם\" " + ("הופעלה" if body.global_unlimited_enabled else "בוטלה"),
            )
        except Exception:
            pass
    if body.global_unlimited_start is not None:
        await set_bot_setting("global_unlimited_start", body.global_unlimited_start.strip())
    if body.global_unlimited_end is not None:
        await set_bot_setting("global_unlimited_end", body.global_unlimited_end.strip())
    if body.global_unlimited_label is not None:
        await set_bot_setting("global_unlimited_label", body.global_unlimited_label.strip())
    if global_unlimited_transitioned is not None:
        try:
            from src.notifier import notify_broadcast
            if global_unlimited_transitioned:
                label = (await get_bot_setting("global_unlimited_label")) or ""
                end   = (await get_bot_setting("global_unlimited_end")) or ""
                msg = "🎁 יש לך הטבה חדשה!\n\n"
                msg += f"{label}\n\n" if label else ""
                msg += "מהיום יש לך גישה לחיפושים ללא הגבלה, כולל כל התכונות המיועדות למנויים (מחיר שוק, דוח PDF, התראות)."
                msg += f"\n\nההטבה בתוקף עד {end[8:10]}/{end[5:7]}/{end[2:4]}." if len(end) == 10 else ""
            else:
                msg = "ℹ️ הטבת \"ללא הגבלה לכולם\" הסתיימה. חשבונך חזר למצב הרגיל שלו — היתרה האישית שלך לא נפגעה."
            await notify_broadcast(msg)
        except Exception:
            pass
    if body.yad2_market_enabled is not None:
        await set_bot_setting("yad2_market_enabled", "1" if body.yad2_market_enabled else "0")
    if body.yad2_market_groups is not None:
        await set_bot_setting("yad2_market_groups", json.dumps(body.yad2_market_groups))
    if body.yad2_market_public is not None:
        await set_bot_setting("yad2_market_public", "1" if body.yad2_market_public else "0")
    if body.yad2_market_public_start is not None:
        await set_bot_setting("yad2_market_public_start", body.yad2_market_public_start.strip())
    if body.yad2_market_public_end is not None:
        await set_bot_setting("yad2_market_public_end", body.yad2_market_public_end.strip())
    if body.yad2_market_public_label is not None:
        await set_bot_setting("yad2_market_public_label", body.yad2_market_public_label.strip())
    if body.yad2_watch_enabled is not None:
        await set_bot_setting("yad2_watch_enabled", "1" if body.yad2_watch_enabled else "0")
    if body.yad2_watch_max is not None:
        await set_bot_setting("yad2_watch_max", str(max(1, body.yad2_watch_max)))
    if body.yad2_watch_groups is not None:
        await set_bot_setting("yad2_watch_groups", json.dumps(body.yad2_watch_groups))
    if body.yad2_watch_public is not None:
        await set_bot_setting("yad2_watch_public", "1" if body.yad2_watch_public else "0")
    if body.yad2_watch_public_start is not None:
        await set_bot_setting("yad2_watch_public_start", body.yad2_watch_public_start.strip())
    if body.yad2_watch_public_end is not None:
        await set_bot_setting("yad2_watch_public_end", body.yad2_watch_public_end.strip())
    if body.yad2_watch_public_label is not None:
        await set_bot_setting("yad2_watch_public_label", body.yad2_watch_public_label.strip())
    if body.pdf_report_enabled is not None:
        await set_bot_setting("pdf_report_enabled", "1" if body.pdf_report_enabled else "0")
    if body.pdf_report_groups is not None:
        await set_bot_setting("pdf_report_groups", json.dumps(body.pdf_report_groups))
    if body.pdf_report_public is not None:
        await set_bot_setting("pdf_report_public", "1" if body.pdf_report_public else "0")
    if body.pdf_report_public_start is not None:
        await set_bot_setting("pdf_report_public_start", body.pdf_report_public_start.strip())
    if body.pdf_report_public_end is not None:
        await set_bot_setting("pdf_report_public_end", body.pdf_report_public_end.strip())
    if body.pdf_report_public_label is not None:
        await set_bot_setting("pdf_report_public_label", body.pdf_report_public_label.strip())
    if body.levi_enabled is not None:
        await set_bot_setting("levi_enabled", "1" if body.levi_enabled else "0")
    if body.levi_public is not None:
        await set_bot_setting("levi_public", "1" if body.levi_public else "0")
    if body.levi_public_start is not None:
        await set_bot_setting("levi_public_start", body.levi_public_start.strip())
    if body.levi_public_end is not None:
        await set_bot_setting("levi_public_end", body.levi_public_end.strip())
    if body.levi_public_label is not None:
        await set_bot_setting("levi_public_label", body.levi_public_label.strip())
    if body.insurance_enabled is not None:
        await set_bot_setting("insurance_enabled", "1" if body.insurance_enabled else "0")
    if body.insurance_public is not None:
        await set_bot_setting("insurance_public", "1" if body.insurance_public else "0")
    if body.insurance_public_start is not None:
        await set_bot_setting("insurance_public_start", body.insurance_public_start.strip())
    if body.insurance_public_end is not None:
        await set_bot_setting("insurance_public_end", body.insurance_public_end.strip())
    if body.insurance_public_label is not None:
        await set_bot_setting("insurance_public_label", body.insurance_public_label.strip())
    return {"ok": True}


@api.get("/api/admin/groups")
async def admin_list_groups(_: dict = Depends(_require_admin)):
    from src.db import execute
    groups_r = await execute(
        "SELECT id, name, created_at FROM user_groups ORDER BY created_at ASC"
    )
    members_r = await execute("SELECT group_id, user_id FROM user_group_members")
    members: dict = {}
    for gid, uid in members_r.rows:
        members.setdefault(gid, []).append(uid)
    return [
        {"id": row[0], "name": row[1], "created_at": row[2], "member_ids": members.get(row[0], [])}
        for row in groups_r.rows
    ]


class GroupCreateBody(BaseModel):
    name: str


@api.post("/api/admin/groups")
async def admin_create_group(body: GroupCreateBody, _: dict = Depends(_require_admin)):
    from src.db import execute
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name required")
    try:
        await execute(
            "INSERT INTO user_groups (name) VALUES (?)", [name]
        )
    except Exception as e:
        if "UNIQUE" in str(e).upper() or "unique" in str(e).lower():
            raise HTTPException(status_code=409, detail="Group name already exists")
        raise
    r = await execute("SELECT id, name, created_at FROM user_groups WHERE name=?", [name])
    if not r.rows:
        raise HTTPException(status_code=500, detail="Failed to create group")
    row = r.rows[0]
    return {"id": row[0], "name": row[1], "created_at": row[2], "member_ids": []}


@api.delete("/api/admin/groups/{group_id}")
async def admin_delete_group(group_id: int, _: dict = Depends(_require_admin)):
    from src.db import execute
    await execute("DELETE FROM user_group_members WHERE group_id=?", [group_id])
    await execute("DELETE FROM user_groups WHERE id=?", [group_id])
    return {"ok": True}


class GroupMemberBody(BaseModel):
    user_id: int


@api.post("/api/admin/groups/{group_id}/members")
async def admin_add_group_member(group_id: int, body: GroupMemberBody, _: dict = Depends(_require_admin)):
    from src.db import execute
    r = await execute("SELECT id FROM user_groups WHERE id=?", [group_id])
    if not r.rows:
        raise HTTPException(status_code=404, detail="Group not found")
    await execute(
        "INSERT OR IGNORE INTO user_group_members (group_id, user_id) VALUES (?, ?)",
        [group_id, body.user_id]
    )
    return {"ok": True}


@api.delete("/api/admin/groups/{group_id}/members/{user_id}")
async def admin_remove_group_member(group_id: int, user_id: int, _: dict = Depends(_require_admin)):
    from src.db import execute
    await execute(
        "DELETE FROM user_group_members WHERE group_id=? AND user_id=?",
        [group_id, user_id]
    )
    return {"ok": True}


def _pkg_json(p):
    return {"id": p[0], "label": p[1], "searches": p[2], "price": p[3], "image_url": p[4], "display_order": p[5], "duration_months": p[6] if len(p) > 6 else 1, "features": p[7] if len(p) > 7 else [], "chips": p[8] if len(p) > 8 else [], "package_type": p[9] if len(p) > 9 else "searches", "is_active": bool(p[10]) if len(p) > 10 else True}


@api.get("/api/admin/packages")
async def admin_list_packages(_: dict = Depends(_require_admin)):
    from src.packages import get_packages
    pkgs = await get_packages(force_reload=True)
    return [_pkg_json(p) for p in pkgs]


class PackageBody(BaseModel):
    label: str
    searches: int
    price: int
    image_url: str = ""
    duration_months: int = 1
    features: list = []
    chips: list = []
    package_type: str = "searches"
    is_active: bool = True


class PackageReorderBody(BaseModel):
    order: list[int]


@api.put("/api/admin/packages/reorder")
async def admin_reorder_packages(body: PackageReorderBody, _: dict = Depends(_require_admin)):
    from src.packages import reorder_packages, get_packages
    if not body.order:
        raise HTTPException(status_code=400, detail="Order list required")
    await reorder_packages(body.order)
    pkgs = await get_packages(force_reload=True)
    return [_pkg_json(p) for p in pkgs]


@api.post("/api/admin/packages")
async def admin_add_package(body: PackageBody, _: dict = Depends(_require_admin)):
    from src.packages import add_package, get_packages
    await add_package(body.label, body.searches, body.price, body.image_url, body.duration_months, body.features, body.chips, package_type=body.package_type, is_active=int(body.is_active))
    pkgs = await get_packages(force_reload=True)
    return [_pkg_json(p) for p in pkgs]


@api.put("/api/admin/packages/{pkg_id}")
async def admin_update_package(pkg_id: int, body: PackageBody, _: dict = Depends(_require_admin)):
    from src.packages import update_package
    await update_package(pkg_id, body.label, body.searches, body.price, body.image_url, body.duration_months, body.features, body.chips, package_type=body.package_type, is_active=int(body.is_active))
    return {"ok": True}


@api.delete("/api/admin/packages/{pkg_id}")
async def admin_delete_package(pkg_id: int, _: dict = Depends(_require_admin)):
    from src.packages import delete_package
    await delete_package(pkg_id)
    return {"ok": True}


def _product_json(p) -> dict:
    (pid, name, description, image_url, price, delivery_type, delivery_time_note, quantity_stock,
     display_order, is_active, availability_status, features) = p
    return {
        "id": pid, "name": name, "description": description, "image_url": image_url, "price": price,
        "delivery_type": delivery_type, "delivery_time_note": delivery_time_note,
        "quantity_stock": quantity_stock, "display_order": display_order, "is_active": bool(is_active),
        "availability_status": availability_status, "features": features,
    }


class ProductBody(BaseModel):
    name: str
    description: str = ""
    image_url: str = ""
    price: int
    delivery_type: str = "manual"
    delivery_time_note: str = ""
    quantity_stock: int = 0
    is_active: bool = True
    availability_status: str = "available"
    features: list = []


class ProductReorderBody(BaseModel):
    order: list[int]


class ProductStockBody(BaseModel):
    text: str


@api.get("/api/admin/products")
async def admin_list_products(_: dict = Depends(_require_admin)):
    from src.products import get_products, available_stock_count
    prods = await get_products(force_reload=True)
    stocks = await asyncio.gather(*(available_stock_count(p[0], p[5]) for p in prods))
    out = []
    for p, stock in zip(prods, stocks):
        item = _product_json(p)
        item["stock_count"] = stock
        out.append(item)
    return out


@api.put("/api/admin/products/reorder")
async def admin_reorder_products(body: ProductReorderBody, _: dict = Depends(_require_admin)):
    from src.products import reorder_products, get_products
    if not body.order:
        raise HTTPException(status_code=400, detail="Order list required")
    await reorder_products(body.order)
    prods = await get_products(force_reload=True)
    return [_product_json(p) for p in prods]


@api.post("/api/admin/products")
async def admin_add_product(body: ProductBody, admin: dict = Depends(_require_admin)):
    from src.products import add_product
    pid = await add_product(
        body.name, body.description, body.image_url, body.price, body.delivery_type,
        body.delivery_time_note, body.quantity_stock, is_active=int(body.is_active),
        availability_status=body.availability_status, features=body.features,
    )
    try:
        from src.activity import log as _log
        await _log("product_created", f"מוצר נוצר: {body.name}", int(admin["id"]))
    except Exception:
        pass
    return {"ok": True, "id": pid}


@api.put("/api/admin/products/{product_id}")
async def admin_update_product(product_id: int, body: ProductBody, admin: dict = Depends(_require_admin)):
    from src.products import update_product
    await update_product(
        product_id, name=body.name, description=body.description, image_url=body.image_url,
        price=body.price, delivery_type=body.delivery_type, delivery_time_note=body.delivery_time_note,
        quantity_stock=body.quantity_stock, is_active=int(body.is_active),
        availability_status=body.availability_status, features=body.features,
    )
    try:
        from src.activity import log as _log
        await _log("product_updated", f"מוצר עודכן: {body.name} (#{product_id})", int(admin["id"]))
    except Exception:
        pass
    return {"ok": True}


@api.delete("/api/admin/products/{product_id}")
async def admin_delete_product(product_id: int, admin: dict = Depends(_require_admin)):
    from src.products import delete_product
    await delete_product(product_id)
    try:
        from src.activity import log as _log
        await _log("product_deleted", f"מוצר נמחק: #{product_id}", int(admin["id"]))
    except Exception:
        pass
    return {"ok": True}


@api.post("/api/admin/products/{product_id}/stock")
async def admin_add_product_stock(product_id: int, body: ProductStockBody, admin: dict = Depends(_require_admin)):
    from src.products import add_stock_units, available_stock_count, get_product
    prod = await get_product(product_id)
    if not prod:
        raise HTTPException(status_code=404, detail="Product not found")
    lines = [line for line in body.text.splitlines() if line.strip()]
    added = await add_stock_units(product_id, lines)
    try:
        from src.activity import log as _log
        await _log("product_stock_added", f"נוסף מלאי: +{added} ל-{prod[1]} (#{product_id})", int(admin["id"]))
    except Exception:
        pass
    return {"added": added, "stock_count": await available_stock_count(product_id, "auto")}


@api.get("/api/admin/products/{product_id}/stock")
async def admin_list_product_stock(product_id: int, _: dict = Depends(_require_admin)):
    from src.products import get_stock_units
    return await get_stock_units(product_id)


@api.delete("/api/admin/products/{product_id}/stock/{unit_id}")
async def admin_delete_product_stock_unit(product_id: int, unit_id: int, admin: dict = Depends(_require_admin)):
    from src.products import delete_stock_unit, available_stock_count
    ok = await delete_stock_unit(product_id, unit_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Stock unit not found or already used")
    try:
        from src.activity import log as _log
        await _log("product_stock_added", f"יחידת מלאי הוסרה: #{unit_id} ממוצר #{product_id}", int(admin["id"]))
    except Exception:
        pass
    return {"ok": True, "stock_count": await available_stock_count(product_id, "auto")}


def _banner_json(b) -> dict:
    (bid, title, subtitle, icon, image_url, color_from, color_to,
     link_type, link_value, placements, display_order, is_active) = b
    return {
        "id": bid, "title": title, "subtitle": subtitle, "icon": icon, "image_url": image_url,
        "color_from": color_from, "color_to": color_to, "link_type": link_type, "link_value": link_value,
        "placements": placements, "display_order": display_order, "is_active": bool(is_active),
    }


class BannerBody(BaseModel):
    title: str
    subtitle: str = ""
    icon: str = "🎁"
    image_url: str = ""
    color_from: str = "#38a169"
    color_to: str = "#276749"
    link_type: str = "page"
    link_value: str = "packages"
    placements: list[str] = ["home"]
    is_active: bool = True


class BannerReorderBody(BaseModel):
    order: list[int]


@api.get("/api/admin/banners")
async def admin_list_banners(_: dict = Depends(_require_admin)):
    from src.banners import get_banners
    return [_banner_json(b) for b in await get_banners(force_reload=True)]


@api.post("/api/admin/banners")
async def admin_add_banner(body: BannerBody, admin: dict = Depends(_require_admin)):
    from src.banners import add_banner
    bid = await add_banner(
        body.title, body.subtitle, body.icon, body.image_url, body.color_from, body.color_to,
        body.link_type, body.link_value, placements=body.placements, is_active=int(body.is_active),
    )
    try:
        from src.activity import log as _log
        await _log("banner_created", f"באנר נוצר: {body.title}", int(admin["id"]))
    except Exception:
        pass
    return {"ok": True, "id": bid}


@api.put("/api/admin/banners/reorder")
async def admin_reorder_banners(body: BannerReorderBody, _: dict = Depends(_require_admin)):
    from src.banners import reorder_banners, get_banners
    if not body.order:
        raise HTTPException(status_code=400, detail="Order list required")
    await reorder_banners(body.order)
    return [_banner_json(b) for b in await get_banners(force_reload=True)]


@api.put("/api/admin/banners/{banner_id}")
async def admin_update_banner(banner_id: int, body: BannerBody, admin: dict = Depends(_require_admin)):
    from src.banners import update_banner
    await update_banner(
        banner_id, title=body.title, subtitle=body.subtitle, icon=body.icon, image_url=body.image_url,
        color_from=body.color_from, color_to=body.color_to, link_type=body.link_type,
        link_value=body.link_value, placements=body.placements, is_active=int(body.is_active),
    )
    try:
        from src.activity import log as _log
        await _log("banner_updated", f"באנר עודכן: {body.title} (#{banner_id})", int(admin["id"]))
    except Exception:
        pass
    return {"ok": True}


@api.delete("/api/admin/banners/{banner_id}")
async def admin_delete_banner(banner_id: int, admin: dict = Depends(_require_admin)):
    from src.banners import delete_banner
    await delete_banner(banner_id)
    try:
        from src.activity import log as _log
        await _log("banner_deleted", f"באנר נמחק: #{banner_id}", int(admin["id"]))
    except Exception:
        pass
    return {"ok": True}


_UPLOADS_DIR = os.path.join(os.path.dirname(__file__), "uploads")
os.makedirs(_UPLOADS_DIR, exist_ok=True)

@api.post("/api/admin/upload-logo")
async def admin_upload_logo(request: Request, _: dict = Depends(_require_admin)):
    import uuid, shutil
    from fastapi import UploadFile
    form = await request.form()
    file = form.get("file")
    if not file or not isinstance(file, UploadFile):
        raise HTTPException(status_code=400, detail="No file")
    ext = os.path.splitext(file.filename)[1].lower() if file.filename else ".png"
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"):
        raise HTTPException(status_code=400, detail="Invalid file type")
    filename = f"{uuid.uuid4().hex}{ext}"
    dest = os.path.join(_UPLOADS_DIR, filename)
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"url": f"/uploads/{filename}"}


@api.get("/api/admin/payment-methods")
async def admin_list_payment_methods(_: dict = Depends(_require_admin)):
    from src.payment_methods import get_payment_methods
    return await get_payment_methods()


class PaymentMethodBody(BaseModel):
    name: str
    logo_url: str = ""
    payment_url: str = ""
    requires_manual_approval: bool = True


@api.post("/api/admin/payment-methods")
async def admin_add_payment_method(body: PaymentMethodBody, _: dict = Depends(_require_admin)):
    from src.payment_methods import add_payment_method
    return await add_payment_method(body.name, body.logo_url, body.payment_url, body.requires_manual_approval)


class PaymentMethodUpdateBody(BaseModel):
    name: str
    logo_url: str = ""
    payment_url: str = ""
    active: bool = True
    requires_manual_approval: bool = True


@api.put("/api/admin/payment-methods/{method_id}")
async def admin_update_payment_method(method_id: int, body: PaymentMethodUpdateBody, _: dict = Depends(_require_admin)):
    from src.payment_methods import update_payment_method
    await update_payment_method(method_id, body.name, body.logo_url, body.payment_url, body.active, body.requires_manual_approval)
    return {"ok": True}


@api.delete("/api/admin/payment-methods/{method_id}")
async def admin_delete_payment_method(method_id: int, _: dict = Depends(_require_admin)):
    from src.payment_methods import delete_payment_method
    await delete_payment_method(method_id)
    return {"ok": True}


@api.put("/api/admin/payment-methods/reorder")
async def admin_reorder_payment_methods(body: dict, _: dict = Depends(_require_admin)):
    from src.payment_methods import reorder_payment_methods
    await reorder_payment_methods(body.get("ids", []))
    return {"ok": True}


def _grants_json(pkgs):
    return [{"id": g[0], "label": g[1], "searches": g[2], "display_order": g[3], "plan_id": g[4] if len(g) > 4 and g[4] else None} for g in pkgs]


class AdminGrantBody(BaseModel):
    label: str
    searches: int          # plan amount: >0 days · -1 = 30 days · -2 = permanent · 0 = reset to free
    plan_id: int | None = None   # subscription plan (packages.id); None = default plan


class AdminGrantReorderBody(BaseModel):
    order: list[int]


@api.get("/api/admin/grants")
async def admin_list_grants(_: dict = Depends(_require_admin)):
    from src.admin_grants import get_admin_grants
    grants = await get_admin_grants(force_reload=True)
    return _grants_json(grants)


@api.put("/api/admin/grants/reorder")
async def admin_reorder_grants(body: AdminGrantReorderBody, _: dict = Depends(_require_admin)):
    from src.admin_grants import reorder_admin_grants, get_admin_grants
    if not body.order:
        raise HTTPException(status_code=400, detail="Order list required")
    await reorder_admin_grants(body.order)
    return _grants_json(await get_admin_grants(force_reload=True))


@api.post("/api/admin/grants")
async def admin_add_grant(body: AdminGrantBody, _: dict = Depends(_require_admin)):
    from src.admin_grants import add_admin_grant, get_admin_grants
    await add_admin_grant(body.label, body.searches, body.plan_id)
    return _grants_json(await get_admin_grants(force_reload=True))


@api.put("/api/admin/grants/{grant_id}")
async def admin_update_grant(grant_id: int, body: AdminGrantBody, _: dict = Depends(_require_admin)):
    from src.admin_grants import update_admin_grant
    await update_admin_grant(grant_id, body.label, body.searches, body.plan_id)
    return {"ok": True}


@api.delete("/api/admin/grants/{grant_id}")
async def admin_delete_grant(grant_id: int, _: dict = Depends(_require_admin)):
    from src.admin_grants import delete_admin_grant
    await delete_admin_grant(grant_id)
    return {"ok": True}


class GrantBody(BaseModel):
    searches: int          # plan amount: >0 days · -1 = 30 days · -2 = permanent · 0 = reset to free
    plan_id: int | None = None


@api.post("/api/admin/users/{user_id}/grant")
async def admin_grant_user(user_id: int, body: GrantBody, admin: dict = Depends(_require_admin)):
    from src.users import admin_grant
    msg = await admin_grant(int(admin["id"]), user_id, body.searches, plan_id=body.plan_id)
    try:
        from src.activity import log as _log
        desc = (
            "מנוי חינם" if body.searches == 0 else
            "ללא הגבלה" if body.searches == -2 else
            ("מנוי חודשי" if body.searches == -1 else f"{body.searches} ימי מנוי")
        )
        await _log("grant", f"הענקה למשתמש {user_id}: {desc}")
    except Exception:
        pass
    try:
        from src.notifier import notify_user_admin_grant
        from src.users import get_quota_expires
        expires = await get_quota_expires(user_id) or ""
        await notify_user_admin_grant(user_id, body.searches, expires)
    except Exception:
        pass
    return {"ok": True, "msg": msg}


class WatchQuotaBody(BaseModel):
    watch_quota: Optional[int] = None  # None = reset to global default


@api.post("/api/admin/users/{user_id}/watch-quota")
async def admin_set_watch_quota(user_id: int, body: WatchQuotaBody, _: dict = Depends(_require_admin)):
    from src.db import execute
    await execute(
        "UPDATE users SET watch_quota=? WHERE user_id=?",
        [body.watch_quota, user_id]
    )
    return {"ok": True}


# ── Tickets (user) ────────────────────────────────────────────────────────────
class TicketCreateBody(BaseModel):
    subject: str
    message: str = ""
    image_url: str = ""


class TicketReplyBody(BaseModel):
    message: str = ""
    image_url: str = ""


_TICKET_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}   # no SVG: it can carry scripts
_TICKET_IMG_MAX = 5 * 1024 * 1024
_TICKET_IMG_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"RIFF")


def _clean_ticket_image(url: str) -> str:
    """Only accept a file this server stored via /api/tickets/upload (no external / traversal URLs)."""
    url = (url or "").strip()
    if not url:
        return ""
    name = url[len("/uploads/"):] if url.startswith("/uploads/") else ""
    if not name or "/" in name or "\\" in name or ".." in name \
            or os.path.splitext(name)[1].lower() not in _TICKET_IMG_EXTS:
        raise HTTPException(status_code=400, detail="Invalid image")
    return url


@api.post("/api/tickets/upload")
async def upload_ticket_image(request: Request, user: dict = Depends(_get_user)):
    """Image attachment for a ticket — any signed-in user (the admin included)."""
    import uuid
    from starlette.datastructures import UploadFile   # what request.form() really returns
    form = await request.form()
    file = form.get("file")
    if not file or not isinstance(file, UploadFile):
        raise HTTPException(status_code=400, detail="No file")
    ext = os.path.splitext(file.filename or "")[1].lower() or ".jpg"
    if ext not in _TICKET_IMG_EXTS:
        raise HTTPException(status_code=400, detail="Invalid file type")
    data = await file.read(_TICKET_IMG_MAX + 1)
    if len(data) > _TICKET_IMG_MAX:
        raise HTTPException(status_code=413, detail="File too large (max 5MB)")
    if not data.startswith(_TICKET_IMG_MAGIC):
        raise HTTPException(status_code=400, detail="Not an image")
    filename = f"t{uuid.uuid4().hex}{ext}"
    with open(os.path.join(_UPLOADS_DIR, filename), "wb") as f:
        f.write(data)
    return {"url": f"/uploads/{filename}"}


@api.post("/api/tickets")
async def create_ticket_api(body: TicketCreateBody, user: dict = Depends(_get_user)):
    from src.tickets import create_ticket
    subject = body.subject.strip()[:120]
    message = body.message.strip()[:2000]
    image   = _clean_ticket_image(body.image_url)
    if not subject or not (message or image):
        raise HTTPException(status_code=400, detail="Subject and message required")
    uid      = int(user["id"])
    username = user.get("username", "")
    name     = user.get("first_name", str(uid))
    ticket_id = await create_ticket(uid, username, name, subject, message, image)
    try:
        from src.notifier import notify_admin_ticket
        await notify_admin_ticket(ticket_id, uid, name, subject, message or "📷 תמונה")
    except Exception:
        pass
    try:
        from src.activity import log as _log
        await _log("ticket_new", f"פנייה חדשה #{ticket_id}: {subject[:60]}", uid, name)
    except Exception:
        pass
    return {"id": ticket_id, "ok": True}


@api.get("/api/tickets")
async def list_tickets_api(user: dict = Depends(_get_user)):
    from src.tickets import get_user_tickets
    return await get_user_tickets(int(user["id"]))


@api.get("/api/tickets/{ticket_id}")
async def get_ticket_api(ticket_id: int, user: dict = Depends(_get_user)):
    from src.tickets import get_ticket, get_ticket_replies
    ticket = await get_ticket(ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")
    if ticket["user_id"] != int(user["id"]) and int(user["id"]) != ADMIN_ID:
        raise HTTPException(status_code=403, detail="Forbidden")
    replies = await get_ticket_replies(ticket_id)
    return {**ticket, "replies": replies}


@api.post("/api/tickets/{ticket_id}/reply")
async def user_reply_ticket(ticket_id: int, body: TicketReplyBody, user: dict = Depends(_get_user)):
    from src.tickets import get_ticket, add_ticket_reply
    ticket = await get_ticket(ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")
    if ticket["user_id"] != int(user["id"]):
        raise HTTPException(status_code=403, detail="Forbidden")
    if ticket["status"] == "closed":
        raise HTTPException(status_code=400, detail="Ticket is closed")
    msg   = body.message.strip()[:2000]
    image = _clean_ticket_image(body.image_url)
    if not msg and not image:
        raise HTTPException(status_code=400, detail="Message required")
    name = user.get("first_name", str(user["id"]))
    await add_ticket_reply(ticket_id, int(user["id"]), name, False, msg, image)
    return {"ok": True}


# ── Tickets (admin) ───────────────────────────────────────────────────────────
@api.get("/api/admin/tickets")
async def admin_list_tickets(status: Optional[str] = None, _: dict = Depends(_require_admin)):
    from src.tickets import admin_get_tickets
    return await admin_get_tickets(status)


@api.get("/api/admin/tickets/{ticket_id}")
async def admin_get_ticket(ticket_id: int, _: dict = Depends(_require_admin)):
    from src.tickets import get_ticket, get_ticket_replies
    ticket = await get_ticket(ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")
    replies = await get_ticket_replies(ticket_id)
    return {**ticket, "replies": replies}


@api.post("/api/admin/tickets/{ticket_id}/reply")
async def admin_reply_ticket(ticket_id: int, body: TicketReplyBody, admin: dict = Depends(_require_admin)):
    from src.tickets import get_ticket, add_ticket_reply
    ticket = await get_ticket(ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")
    msg   = body.message.strip()[:2000]
    image = _clean_ticket_image(body.image_url)
    if not msg and not image:
        raise HTTPException(status_code=400, detail="Message required")
    await add_ticket_reply(ticket_id, int(admin["id"]), "תמיכה", True, msg, image)
    try:
        from src.notifier import notify_user_ticket_reply
        await notify_user_ticket_reply(ticket["user_id"], ticket_id, ticket["subject"],
                                       (msg + "\n\n📷 צורפה תמונה — פתח את הפנייה לצפייה").strip() if image else msg)
    except Exception:
        pass
    try:
        from src.activity import log as _log
        await _log("ticket_reply", f"תגובת מנהל לפנייה #{ticket_id}", int(admin["id"]), "admin")
    except Exception:
        pass
    return {"ok": True}


class TicketStatusBody(BaseModel):
    status: str


@api.patch("/api/admin/tickets/{ticket_id}/status")
async def admin_update_ticket_status(ticket_id: int, body: TicketStatusBody, _: dict = Depends(_require_admin)):
    from src.tickets import update_ticket_status
    if body.status not in ("open", "in_progress", "closed"):
        raise HTTPException(status_code=400, detail="Invalid status")
    await update_ticket_status(ticket_id, body.status)
    try:
        from src.activity import log as _log
        await _log("ticket_status", f"סטטוס פנייה #{ticket_id} → {body.status}")
    except Exception:
        pass
    return {"ok": True}


@api.get("/api/admin/payments")
async def admin_list_payments(_: dict = Depends(_require_admin)):
    from src.db import execute
    r = await execute(
        "SELECT ref, phone, searches, price, label, created_at FROM pending_payments ORDER BY created_at DESC"
    )
    return [{"ref": row[0], "user_id": row[1], "searches": row[2], "price": row[3], "label": row[4], "created_at": row[5]} for row in r.rows]


@api.post("/api/admin/payments/{ref}/approve")
async def admin_approve_payment(ref: str, admin: dict = Depends(_require_admin)):
    from src.db import execute
    r = await execute(
        "SELECT phone, searches, label, COALESCE(duration_months,1), COALESCE(package_type,'searches'), product_id, "
        "COALESCE(product_quantity,1) FROM pending_payments WHERE ref=?", [ref])
    if not r.rows:
        raise HTTPException(status_code=404, detail="Payment not found")
    user_id, searches, label, duration_months, package_type, product_id, product_quantity = (
        int(r.rows[0][0]), r.rows[0][1], r.rows[0][2], int(r.rows[0][3]), r.rows[0][4], r.rows[0][5], int(r.rows[0][6]),
    )
    result_status = await _grant_payment(
        user_id, searches, label, duration_months, package_type,
        ref=ref, product_id=product_id, product_quantity=product_quantity,
    )
    await execute("DELETE FROM pending_payments WHERE ref=?", [ref])
    await execute(
        "UPDATE paypal_transactions SET status=?, updated_at=datetime('now') WHERE ref=?", [result_status, ref]
    )
    await _order_notify(ref, result_status)
    # Product orders get their own delivery-specific message from
    # _grant_payment/deliver_order — the generic "X searches added" wording
    # doesn't apply and would additionally double-notify the buyer.
    if result_status == "completed" and package_type != "product":
        try:
            from src.notifier import notify_user_payment_approved
            await notify_user_payment_approved(user_id, label, searches)
        except Exception:
            pass
    try:
        from src.activity import log as _log
        if package_type == "product":
            reward_desc = "ממתין למשלוח ידני" if result_status == "pending_delivery" else "נשלח אוטומטית"
        else:
            reward_desc = "התראות" if package_type == "alerts" else f"{searches} חיפושים"
        desc = f"תשלום אושר: {label} ({reward_desc}) למשתמש {user_id}"
        await _log("payment_approved", desc)
    except Exception:
        pass
    return {"ok": True}


@api.post("/api/admin/users/{user_id}/revoke-subscription")
async def admin_revoke_subscription(user_id: int, _: dict = Depends(_require_admin)):
    from src.db import execute
    from src.users import remove_from_subscribers
    await remove_from_subscribers(user_id)
    await execute(
        "UPDATE users SET searches_quota = 0, searches_done = 0, quota_expires = NULL WHERE user_id = ?",
        [user_id]
    )
    try:
        from src.activity import log as _log
        await _log("subscription_revoked", f"מנוי הוסר ידנית למשתמש {user_id}")
    except Exception:
        pass
    return {"ok": True}


@api.post("/api/admin/payments/{ref}/decline")
async def admin_decline_payment(ref: str, _: dict = Depends(_require_admin)):
    from src.db import execute
    r = await execute("SELECT phone, label FROM pending_payments WHERE ref=?", [ref])
    if not r.rows:
        raise HTTPException(status_code=404, detail="Payment not found")
    user_id, label = int(r.rows[0][0]), r.rows[0][1]
    await execute("DELETE FROM pending_payments WHERE ref=?", [ref])
    await execute(
        "UPDATE paypal_transactions SET status='declined', updated_at=datetime('now') WHERE ref=?", [ref]
    )
    await _order_notify(ref, "declined")
    try:
        from src.notifier import notify_user_payment_declined
        await notify_user_payment_declined(user_id, label)
    except Exception:
        pass
    try:
        from src.activity import log as _log
        await _log("payment_declined", f"תשלום נדחה: {label} למשתמש {user_id}")
    except Exception:
        pass
    return {"ok": True}


@api.post("/api/admin/orders/{ref}/approve")
async def admin_order_approve(ref: str, admin: dict = Depends(_require_admin)):
    """Admin manually approves an order regardless of PayPal status.

    Routes through _grant_payment (like admin_approve_payment already does)
    instead of hardcoding a search-package grant — a prior version of this
    endpoint always called admin_grant+add_to_subscribers regardless of
    package_type, which incorrectly granted search credits for 'alerts' and
    'product' orders approved from this endpoint."""
    if not await _approve_order(ref, completed_label="admin_approved", note="אישור מנהל ידני"):
        raise HTTPException(status_code=404, detail="Order not found")
    return {"ok": True}


async def _approve_order(ref: str, *, completed_label: str, note: str) -> bool:
    """Grant the reward of an order (by its paypal_transactions row) and close it. Shared by the admin's manual
    approval and the automatic crypto detection. False when the order doesn't exist."""
    from src.db import execute as _dbexec
    r = await _dbexec(
        "SELECT user_id, label, searches, COALESCE(duration_months,1), COALESCE(package_type,'searches'), product_id, "
        "COALESCE(product_quantity,1) FROM paypal_transactions WHERE ref=?",
        [ref],
    )
    if not r.rows:
        return False
    user_id, label, searches, duration_months, package_type, product_id, product_quantity = (
        int(r.rows[0][0]), r.rows[0][1], r.rows[0][2], int(r.rows[0][3]), r.rows[0][4], r.rows[0][5], int(r.rows[0][6]),
    )
    result_status = await _grant_payment(
        user_id, searches, label, duration_months, package_type,
        ref=ref, product_id=product_id, product_quantity=product_quantity,
    )
    await _dbexec("DELETE FROM pending_payments WHERE ref=?", [ref])
    status_label = completed_label if result_status == "completed" else result_status
    await _dbexec(
        "UPDATE paypal_transactions SET status=?, updated_at=datetime('now') WHERE ref=?",
        [status_label, ref],
    )
    await _order_notify(ref, status_label)
    # Product orders get their own delivery-specific message from
    # _grant_payment/deliver_order — skip the generic "plan added" DM.
    if result_status == "completed" and package_type != "product":
        try:
            from src.notifier import notify_user_payment_approved
            await notify_user_payment_approved(user_id, label, searches)
        except Exception:
            pass
    try:
        from src.activity import log as _alog
        await _alog("payment_approved", f"{note}: {label} למשתמש {user_id}")
    except Exception:
        pass
    return True


@api.post("/api/admin/orders/{ref}/cancel")
async def admin_order_cancel(ref: str, _: dict = Depends(_require_admin)):
    """Admin manually cancels an order immediately. For product orders,
    restores any stock already claimed/decremented at capture time."""
    from src.db import execute as _dbexec
    r = await _dbexec(
        "SELECT user_id, label, COALESCE(package_type,'searches'), product_id, delivery_type, status, delivery_content "
        "FROM paypal_transactions WHERE ref=?", [ref])
    if not r.rows:
        raise HTTPException(status_code=404, detail="Order not found")
    user_id, label, package_type, product_id, delivery_type, status, delivery_content = r.rows[0]
    if package_type == "product" and product_id:
        from src.products import restore_stock_unit, restore_manual_stock
        if delivery_type == "auto" and delivery_content:
            await restore_stock_unit(ref)
        elif delivery_type == "manual" and status == "pending_delivery":
            await restore_manual_stock(int(product_id))
    await _dbexec("DELETE FROM pending_payments WHERE ref=?", [ref])
    await _dbexec(
        "UPDATE paypal_transactions SET status='admin_cancelled', updated_at=datetime('now') WHERE ref=?",
        [ref],
    )
    await _order_notify(ref, "admin_cancelled")
    try:
        from src.activity import log as _alog
        await _alog("payment_declined", f"ביטול מנהל ידני: {ref}")
    except Exception:
        pass
    return {"ok": True}


@api.post("/api/admin/orders/{ref}/deliver")
async def admin_deliver_order(ref: str, body: dict, admin: dict = Depends(_require_admin)):
    """Admin sends manual-delivery content for a pending_delivery product order."""
    content = (body.get("content") or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="content is required")
    from src.products import deliver_order
    ok = await deliver_order(ref, content)
    if not ok:
        raise HTTPException(status_code=400, detail="Order not found or not pending delivery")
    await _order_notify(ref, "completed")
    return {"ok": True}


@api.get("/api/admin/paypal/transactions")
async def admin_paypal_transactions(_: dict = Depends(_require_admin)):
    from src.db import execute
    r = await execute(
        "SELECT pt.id, pt.ref, pt.paypal_order_id, pt.user_id, "
        "COALESCE(u.username, ''), COALESCE(u.full_name, ''), "
        "pt.amount, pt.currency, pt.label, pt.searches, pt.status, pt.error, pt.created_at, pt.updated_at, "
        "COALESCE(pt.package_type,'searches'), pt.product_id, pt.delivery_type "
        "FROM paypal_transactions pt "
        "LEFT JOIN users u ON u.user_id = pt.user_id "
        "ORDER BY pt.created_at DESC LIMIT 200"
    )
    results = []
    for row in r.rows:
        results.append({
            "id": row[0], "ref": row[1], "paypal_order_id": row[2], "user_id": row[3],
            "username": row[4], "full_name": row[5],
            "amount": row[6], "currency": row[7], "label": row[8], "searches": row[9],
            "status": row[10], "error": row[11], "created_at": row[12], "updated_at": row[13],
            "package_type": row[14], "product_id": row[15], "delivery_type": row[16],
        })
    return results


@api.get("/api/admin/codes")
async def admin_list_codes(_: dict = Depends(_require_admin)):
    from src.db import execute
    r = await execute(
        "SELECT c.code, c.searches, c.unlimited, c.single_use, c.expires, c.used_by, c.used_at, c.created, c.plan_id, p.label "
        "FROM codes c LEFT JOIN packages p ON p.id = c.plan_id ORDER BY c.created DESC"
    )
    return [{
        "code": row[0], "searches": row[1], "unlimited": bool(row[2]),
        "single_use": bool(row[3]), "expires": row[4],
        "used_by": row[5], "used_at": row[6], "created": row[7],
        "plan_id": row[8], "plan_label": row[9] or "",
    } for row in r.rows]


class CodeCreateBody(BaseModel):
    searches: int = 7            # plan DAYS the code grants (0 + unlimited = permanent plan)
    unlimited: bool = False
    single_use: bool = True
    monthly: bool = False
    plan_id: int | None = None   # subscription plan (packages.id); None = default plan


@api.post("/api/admin/codes")
async def admin_create_code(body: CodeCreateBody, _: dict = Depends(_require_admin)):
    from src.users import generate_code
    code = await generate_code(
        searches=body.searches,
        unlimited=body.unlimited,
        single_use=body.single_use,
        monthly=body.monthly,
        plan_id=body.plan_id,
    )
    try:
        from src.activity import log as _log
        desc = "מסלול קבוע" if (body.unlimited and body.searches <= 0) else f"{30 if body.monthly else body.searches} ימי מנוי"
        await _log("code_created", f"קוד גישה נוצר: {code} ({desc})")
    except Exception:
        pass
    return {"code": code}


@api.delete("/api/admin/codes/{code}")
async def admin_delete_code(code: str, _: dict = Depends(_require_admin)):
    from src.db import execute
    await execute("DELETE FROM codes WHERE code=?", [code])
    try:
        from src.activity import log as _log
        await _log("code_deleted", f"קוד גישה נמחק: {code}")
    except Exception:
        pass
    return {"ok": True}


class BroadcastBody(BaseModel):
    message: str
    image_b64: str = ""
    send_at: str | None = None   # ISO-8601 timestamp; when set the broadcast is scheduled instead of sent now


@api.post("/api/admin/broadcast")
async def admin_broadcast(body: BroadcastBody, admin: dict = Depends(_require_admin)):
    from src.db import execute as _db_execute
    msg = body.message.strip()[:2000]
    if not msg:
        raise HTTPException(status_code=400, detail="Empty message")
    if body.send_at:
        from src import scheduled_broadcast as sb
        try:
            when = sb.parse_when(body.send_at)
        except (ValueError, OverflowError):
            raise HTTPException(status_code=400, detail="invalid send_at")
        problem = sb.validate_when(when)
        if problem:
            raise HTTPException(status_code=400, detail=problem)
        if len(body.image_b64) > sb.MAX_IMAGE_CHARS:
            raise HTTPException(status_code=413, detail="image too large")
        if await sb.is_duplicate(msg, when):
            raise HTTPException(status_code=409, detail="שידור זהה כבר מתוזמן לאותה שעה")
        row = await sb.create(msg, body.image_b64, when, admin["id"])
        try:
            from src.activity import log as _log
            await _log("broadcast", f"שידור תוזמן ל-{row['send_at']} UTC: {msg[:60]}")
        except Exception:
            pass
        return {"ok": True, "scheduled": True, **sb.public(row)}
    if body.image_b64:
        from src.notifier import notify_broadcast_photo
        result = await notify_broadcast_photo(msg, body.image_b64)
    else:
        from src.notifier import notify_broadcast
        result = await notify_broadcast(msg)
    try:
        await _db_execute(
            "INSERT INTO broadcast_history (message, has_image, sent, failed) VALUES (?, ?, ?, ?)",
            [msg, 1 if body.image_b64 else 0, result.get("sent", 0), result.get("failed", 0)],
        )
    except Exception:
        pass
    try:
        from src.activity import log as _log
        await _log("broadcast", f"שידור נשלח: {msg[:80]}{'...' if len(msg) > 80 else ''}")
    except Exception:
        pass
    return result


@api.get("/api/admin/broadcast/scheduled")
async def admin_broadcast_scheduled(_: dict = Depends(_require_admin)):
    from src import scheduled_broadcast as sb
    return [sb.public(r) for r in await sb.list_recent()]


@api.delete("/api/admin/broadcast/scheduled/{sid}")
async def admin_cancel_scheduled_broadcast(sid: int, _: dict = Depends(_require_admin)):
    from src import scheduled_broadcast as sb
    if not await sb.cancel(sid):
        raise HTTPException(status_code=409, detail="not pending (already sent, cancelled or not found)")
    return {"ok": True}


@api.get("/api/admin/broadcast/history")
async def admin_broadcast_history(_: dict = Depends(_require_admin)):
    from src.db import execute as _db_execute
    r = await _db_execute(
        "SELECT id, message, has_image, sent, failed, sent_at FROM broadcast_history ORDER BY sent_at DESC LIMIT 50"
    )
    return [
        {"id": row[0], "message": row[1], "has_image": bool(row[2]),
         "sent": row[3], "failed": row[4], "sent_at": row[5]}
        for row in r.rows
    ]


class DirectMessageBody(BaseModel):
    message: str


@api.post("/api/admin/users/{user_id}/message")
async def admin_send_user_message(user_id: int, body: DirectMessageBody, _: dict = Depends(_require_admin)):
    from src.notifier import send_user_message
    msg = body.message.strip()[:2000]
    if not msg:
        raise HTTPException(status_code=400, detail="Empty message")
    ok = await send_user_message(user_id, msg)
    try:
        from src.activity import log as _log
        await _log("message", f"הודעה ישירה נשלחה למשתמש {user_id}: {msg[:60]}{'...' if len(msg) > 60 else ''}")
    except Exception:
        pass
    return {"ok": ok}


@api.get("/api/admin/referrals")
async def admin_all_referrals(_: dict = Depends(_require_admin)):
    from src.db import execute
    r = await execute(
        """SELECT rf.id, rf.referrer_id, rf.referee_id, rf.bonus, rf.joined_at,
                  ru.username AS referrer_username, ru.full_name AS referrer_name,
                  ru.searches_quota AS referrer_quota, ru.searches_done AS referrer_done,
                  eu.username AS referee_username, eu.full_name AS referee_name,
                  eu.searches_quota AS referee_quota, eu.searches_done AS referee_done,
                  COALESCE(rf.bonus_days, 0) AS bonus_days
           FROM referrals rf
           LEFT JOIN users ru ON ru.user_id = rf.referrer_id
           LEFT JOIN users eu ON eu.user_id = rf.referee_id
           ORDER BY rf.joined_at DESC"""
    )
    rows = []
    for row in r.rows:
        def _name(uid, uname, fname):
            if uname: return f"@{uname}"
            if fname: return fname
            return f"id:{uid}"
        referrer_quota = row[7]
        referee_quota  = row[11]
        rows.append({
            "id":                    row[0],
            "referrer_id":           row[1],
            "referee_id":            row[2],
            "bonus":                 row[3],
            "bonus_days":            row[13],
            "joined_at":             row[4],
            "referrer_name":         _name(row[1], row[5], row[6]),
            "referrer_searches_left": -1 if referrer_quota == -1 else 0,
            "referee_name":          _name(row[2], row[9], row[10]),
            "referee_searches_left": -1 if referee_quota == -1 else 0,
        })
    return {"referrals": rows, "count": len(rows), "total_bonus": sum(r["bonus"] for r in rows), "total_bonus_days": sum(r["bonus_days"] for r in rows)}


@api.get("/api/admin/users/{user_id}/referrals")
async def admin_user_referrals(user_id: int, _: dict = Depends(_require_admin)):
    from src.users import get_referrals
    refs = await get_referrals(user_id)
    total_bonus = sum(r["bonus"] for r in refs)
    return {"referrals": refs, "count": len(refs), "total_bonus": total_bonus,
            "total_bonus_days": sum(r.get("bonus_days", 0) for r in refs)}


@api.get("/api/admin/users/{user_id}/history")
async def admin_user_history(user_id: int, _: dict = Depends(_require_admin)):
    from src.db import execute
    r = await execute(
        "SELECT plate, searched_at FROM search_history WHERE user_id = ? "
        "ORDER BY searched_at DESC LIMIT 100",
        [user_id],
    )
    return [{"plate": row[0], "searched_at": row[1]} for row in r.rows]


@api.get("/api/admin/users/{user_id}/tickets")
async def admin_user_tickets(user_id: int, _: dict = Depends(_require_admin)):
    from src.tickets import admin_get_user_tickets
    return await admin_get_user_tickets(user_id)


@api.get("/api/admin/users/{user_id}/sent-messages")
async def admin_user_sent_messages(user_id: int, _: dict = Depends(_require_admin)):
    from src.users import get_sent_messages
    return await get_sent_messages(user_id)


@api.post("/api/admin/users/{user_id}/broadcast-consent")
async def admin_toggle_broadcast_consent(user_id: int, _: dict = Depends(_require_admin)):
    from src.users import set_broadcast_consent, get_broadcast_consent
    current = await get_broadcast_consent(user_id)
    new_val = not current
    await set_broadcast_consent(user_id, new_val)
    return {"ok": True, "broadcast_consent": new_val}


@api.post("/api/admin/users/{user_id}/block")
async def admin_toggle_block(user_id: int, _: dict = Depends(_require_admin)):
    from src.db import execute
    r = await execute("SELECT blocked FROM users WHERE user_id=?", [user_id])
    if not r.rows:
        raise HTTPException(status_code=404, detail="User not found")
    current = r.rows[0][0]
    new_val = 0 if current else 1
    await execute("UPDATE users SET blocked=? WHERE user_id=?", [new_val, user_id])
    try:
        from src.activity import log as _log
        etype = "block" if new_val else "unblock"
        await _log(etype, f"משתמש {user_id} {'נחסם' if new_val else 'שוחרר'}")
    except Exception:
        pass
    return {"ok": True, "blocked": bool(new_val)}


class ConfirmBody(BaseModel):
    confirm: str = ""


@api.post("/api/admin/maintenance/reset-purchases")
async def admin_reset_purchases(body: ConfirmBody, _: dict = Depends(_require_admin)):
    """Wipe the purchase / payment history (orders ledger + pending payments) and restart the order
    counter. Test-data cleanup: irreversible, requires {"confirm": "RESET"}. Sends nothing to users."""
    if body.confirm != "RESET":
        raise HTTPException(status_code=400, detail="Confirmation required")
    from src.db import execute, set_bot_setting
    counts = {}
    for table in ("paypal_transactions", "pending_payments"):
        r = await execute(f"SELECT COUNT(*) FROM {table}")
        counts[table] = r.rows[0][0] if r.rows else 0
        await execute(f"DELETE FROM {table}")
    await set_bot_setting("order_sequence", "0")
    try:
        from src.activity import log as _log
        await _log("admin", f"איפוס היסטוריית רכישות ותשלומים ({counts['paypal_transactions']} הזמנות)", int(_["id"]), "")
    except Exception:
        pass
    return {"ok": True, "deleted": counts}


@api.post("/api/admin/maintenance/grant-premium-all")
async def admin_grant_premium_all(body: ConfirmBody, admin: dict = Depends(_require_admin)):
    """Put every non-blocked user except the admin on the Premium plan (unlimited, all features)
    for 30 days from now, like a join promo, and add them to the subscribers group.
    SILENT: no message is sent to anyone. Requires {"confirm": "GRANT"}."""
    if body.confirm != "GRANT":
        raise HTTPException(status_code=400, detail="Confirmation required")
    import datetime
    from src.db import execute
    expires = (datetime.datetime.now() + datetime.timedelta(days=30)).isoformat()
    admin_id = int(admin["id"])
    before = await execute("SELECT COUNT(*) FROM users WHERE blocked = 0 AND user_id != ?", [admin_id])
    await execute(
        "UPDATE users SET searches_quota = -1, searches_done = 0, quota_expires = ? WHERE blocked = 0 AND user_id != ?",
        [expires, admin_id],
    )
    grp = await execute("SELECT id FROM user_groups WHERE name='מנויים' LIMIT 1")
    if grp.rows:
        await execute(
            "INSERT OR IGNORE INTO user_group_members (group_id, user_id) "
            "SELECT ?, user_id FROM users WHERE blocked = 0 AND user_id != ?",
            [grp.rows[0][0], admin_id],
        )
    try:
        from src.activity import log as _log
        await _log("admin", f"מסלול Premium ל-30 יום לכל המשתמשים (ללא הודעות) עד {expires[:10]}", admin_id, "")
    except Exception:
        pass
    return {"ok": True, "users": before.rows[0][0] if before.rows else 0, "expires": expires}


class GiftAllBody(BaseModel):
    searches: int = 0
    message: str = ""
    image_b64: str = ""
    gift_type: str = "days"  # "days" (searches = number of days) | "monthly" (30 days)
    plan_id: int | None = None
    notify_only: bool = False  # send the personal totals message without granting again


@api.post("/api/admin/gift-all")
async def admin_gift_all(body: GiftAllBody, _: dict = Depends(_require_admin)):
    import datetime, math
    from src.db import execute
    msg = body.message.strip()[:500]

    from src.users import default_plan_id
    days = 30 if body.gift_type == "monthly" else int(body.searches)
    if days < 1:
        raise HTTPException(status_code=400, detail="days must be >= 1")
    now = datetime.datetime.now()
    if not body.notify_only:
        plan_id = body.plan_id or await default_plan_id()
        # One statement for everyone: a live plan is extended, a permanent one is left alone, free users start a plan.
        await execute(
            "UPDATE users SET "
            "quota_expires = CASE "
            "  WHEN searches_quota = -1 AND quota_expires IS NULL THEN NULL "
            "  WHEN searches_quota = -1 AND quota_expires > ? THEN strftime('%Y-%m-%dT%H:%M:%S', quota_expires, ?) "
            "  ELSE ? END, "
            "plan_id = CASE WHEN searches_quota = -1 AND quota_expires IS NULL THEN plan_id ELSE COALESCE(?, plan_id) END, "
            "searches_quota = -1 "
            "WHERE blocked = 0",
            [now.isoformat(), f"+{days} days", (now + datetime.timedelta(days=days)).isoformat(), plan_id],
        )
        grp = await execute("SELECT id FROM user_groups WHERE name='מנויים' LIMIT 1")
        if grp.rows:
            await execute(
                "INSERT OR IGNORE INTO user_group_members (group_id, user_id) SELECT ?, user_id FROM users WHERE blocked = 0",
                [grp.rows[0][0]],
            )

    # Personal message per user: days received + their new total and expiry date.
    rows = await execute(
        "SELECT user_id, searches_quota, quota_expires FROM users WHERE blocked = 0")
    texts: dict[int, str] = {}
    for uid, quota, expires in rows.rows:
        if quota == -1 and not expires:
            total_line = "♾️ המנוי שלך קבוע וללא הגבלה — המתנה לא שינתה אותו."
        elif expires:
            try:
                exp_dt = datetime.datetime.fromisoformat(str(expires))
            except ValueError:
                exp_dt = None
            if exp_dt:
                total_days = max(0, math.ceil((exp_dt - now).total_seconds() / 86400))
                total_line = (f"📅 סך הכל יש לך עכשיו {total_days} ימי Premium "
                              f"(עד {exp_dt.strftime('%d/%m/%Y')}), כולל התוספת.")
            else:
                total_line = ""
        else:
            total_line = ""
        head = f"🎁 קיבלת {days} ימי מנוי Premium במתנה!"
        texts[int(uid)] = "\n\n".join(x for x in (head, msg, total_line) if x)

    log_desc = (f"עדכון יתרת מתנה לכולם (+{days} ימים, בלי הענקה נוספת). הודעה: {msg[:60]}"
                if body.notify_only else
                f"מתנה לכולם: +{days} ימי מנוי. הודעה: {msg[:60]}")
    notified = 0
    try:
        from src.notifier import notify_broadcast_personalized
        result = await notify_broadcast_personalized(texts, body.image_b64)
        notified = result.get("sent", 0)
    except Exception:
        pass
    try:
        from src.activity import log as _log
        await _log("grant", log_desc)
    except Exception:
        pass
    return {"ok": True, "gift_type": body.gift_type, "searches": body.searches,
            "notified": notified, "notify_only": body.notify_only}


@api.get("/api/admin/unreachable")
async def admin_unreachable(_: dict = Depends(_require_admin)):
    from src.unreachable import list_unreachable
    return {"users": await list_unreachable()}


@api.post("/api/admin/unreachable/probe")
async def admin_unreachable_probe(_: dict = Depends(_require_admin)):
    """Quiet reachability check of every user; runs in the background, the
    list endpoint shows the results as they land."""
    import asyncio as _asyncio
    from src.notifier import probe_unreachable

    async def _run():
        try:
            await probe_unreachable()
        except Exception:
            pass

    _asyncio.create_task(_run())
    return {"ok": True, "started": True}


class DeleteUnreachableBody(BaseModel):
    user_ids: list[int] = []
    confirm: str = ""


@api.post("/api/admin/unreachable/delete")
async def admin_unreachable_delete(body: DeleteUnreachableBody, admin: dict = Depends(_require_admin)):
    """Delete confirmed-unreachable users and all their data (payment ledger
    stays anonymised, as in delete_user_data). Only ids currently recorded as
    unreachable are deleted; requires {"confirm": "DELETE"}."""
    if body.confirm != "DELETE":
        raise HTTPException(status_code=400, detail="Confirmation required")
    from src.db import execute
    from src.users import delete_user_data
    admin_id = int(admin["id"])
    recorded = {int(r[0]) for r in (await execute(
        "SELECT user_id FROM unreachable_users")).rows}
    targets = [int(u) for u in body.user_ids if int(u) in recorded and int(u) != admin_id]
    for uid in targets:
        await delete_user_data(uid)
    try:
        from src.activity import log as _log
        await _log("admin", f"נמחקו {len(targets)} משתמשים לא נגישים (חסמו/מחקו)", admin_id, "")
    except Exception:
        pass
    return {"ok": True, "deleted": len(targets)}


@api.get("/api/admin/activity")
async def admin_get_activity(limit: int = 100, _: dict = Depends(_require_admin)):
    from src.activity import get_log
    return await get_log(min(limit, 200))


@api.get("/api/vehicle/{plate}/market-price")
async def vehicle_market_price(plate: str, user: dict = Depends(_get_user)):
    await _ensure_not_maintenance(user)
    from src.api.gov_api import fetch_vehicle_data
    from src.cache import cache
    from src.yad2 import get_market_price_cached, build_url
    from src.db import get_bot_setting, execute

    # Check feature flag
    yad2_enabled = (await get_bot_setting("yad2_market_enabled")) == "1"
    if not yad2_enabled:
        raise HTTPException(status_code=403, detail="disabled")

    user_id = int(user["id"])
    public_on    = (await get_bot_setting("yad2_market_public")) == "1"
    allowed      = await yad2_market_authorized(user_id)

    # Always fetch data — unauthorized users see a blurred teaser
    clean = await _resolve_plate(plate)
    record = cache.get(clean)
    if record is None:
        record = await fetch_vehicle_data(clean)
        if record:
            cache.set(clean, record)
    if not record:
        raise HTTPException(status_code=404, detail="רכב לא נמצא")

    make  = str(record.get("tozeret_nm") or "").strip()
    model = str(record.get("kinuy_mishari") or record.get("degem_nm") or "").strip()
    year  = record.get("shnat_yitzur") or ""
    market = await get_market_price_cached(make, model, year)

    # Price trend is derived from the market numbers: authorized users only,
    # exactly like the numbers themselves (locked users get null, no leak).
    trend = None
    if allowed and market:
        from src.price_history import get_trend
        trend = await get_trend(make, model, year)

    public_label = (await get_bot_setting("yad2_market_public_label")) or "" if public_on else ""
    return {
        "authorized":   allowed,
        "public_label": public_label,
        "year":         year,
        "yad2_url":     build_url(record) if allowed else None,
        "market":       market,
        "trend":        trend,
    }


@api.get("/api/admin/market-price")
async def admin_market_price(plate: str, _: dict = Depends(_require_admin)):
    from src.api.gov_api import fetch_vehicle_data
    from src.cache import cache
    from src.yad2 import get_market_price_cached, build_url

    clean = plate.replace("-", "").replace(" ", "")
    record = cache.get(clean)
    if record is None:
        record = await fetch_vehicle_data(clean)
        if record:
            cache.set(clean, record)
    if not record:
        raise HTTPException(status_code=404, detail="רכב לא נמצא")

    make  = str(record.get("tozeret_nm") or "").strip()
    model = str(record.get("kinuy_mishari") or record.get("degem_nm") or "").strip()
    year  = record.get("shnat_yitzur") or ""

    market = await get_market_price_cached(make, model, year)

    return {
        "plate":  clean,
        "make":   make,
        "model":  model,
        "year":   year,
        "color":  record.get("tzeva_rechev") or "",
        "yad2_url": build_url(record),
        "market": market,
    }


@api.get("/api/user/referrals")
async def user_referrals_list(user: dict = Depends(_get_user)):
    from src.users import get_referrals
    return await get_referrals(int(user["id"]))


@api.get("/api/user/referral")
async def user_referral_info(user: dict = Depends(_get_user)):
    from src.users import get_referral_count
    from src.db import get_bot_setting
    uid = int(user["id"])
    count = await get_referral_count(uid)
    bot_username = os.environ.get("BOT_USERNAME", "israelcarinfobot")
    link = f"https://t.me/{bot_username}?start=ref_{uid}"
    days_str = await get_bot_setting("referral_bonus_premium_days")
    bonus_days = int(days_str) if days_str and days_str.isdigit() else 0
    # Every referral earns Premium days; `bonus`/`premium` kept for older clients.
    return {"link": link, "count": count, "bonus": 0, "total_earned": 0,
            "premium": True, "bonus_days": bonus_days}



# ── Yad2 proxy (Israeli IP bypass) ──────────────────────────────────────────
_YAD2_SECRET       = os.environ.get("YAD2_PROXY_SECRET", "carinfo2026")
_YAD2_LOOKALIKE    = "https://gw.yad2.co.il/lookalike/vehicles/cars"
_YAD2_FEED         = "https://gw.yad2.co.il/feed/vehicles/cars"
_YAD2_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "he-IL,he;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://www.yad2.co.il/vehicles/cars",
    "Origin": "https://www.yad2.co.il",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-site",
}

@api.get("/yad2")
async def yad2_proxy(
    request: Request,
    secret: str = "",
    manufacturer: Optional[str] = None,
    model: Optional[str] = None,
    year: Optional[str] = None,
    rows: int = 100,
    type: str = "lookalike",
):
    if secret != _YAD2_SECRET:
        raise HTTPException(status_code=403, detail="forbidden")

    import urllib.request as _ureq, gzip as _gzip, zlib as _zlib
    from urllib.parse import urlencode as _ue

    base = _YAD2_FEED if type == "feed" else _YAD2_LOOKALIKE
    params: dict = {"rows": rows}
    if manufacturer: params["manufacturer"] = manufacturer
    if model:        params["model"]        = model
    if year:         params["year"]         = year

    yad2_url = f"{base}?{_ue(params)}"
    req = _ureq.Request(yad2_url, headers=_YAD2_HEADERS)

    def _fetch() -> tuple[bytes, str]:   # blocking urllib → worker thread, never on the event loop
        with _ureq.urlopen(req, timeout=15) as resp:
            return resp.read(), resp.headers.get("Content-Encoding", "")

    try:
        raw, encoding = await asyncio.to_thread(_fetch)
        if "gzip"    in encoding: raw = _gzip.decompress(raw)
        elif "deflate" in encoding: raw = _zlib.decompress(raw)
        data = json.loads(raw.decode("utf-8"))
        # Normalise feed response so callers get {data: [...items]}
        if type == "feed":
            items = (
                data.get("data", {}).get("feed") if isinstance(data.get("data"), dict) else None
            ) or data.get("data") or []
            if not isinstance(items, list): items = []
            data = {"data": items, "total": len(items)}
        return JSONResponse(content=data)
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


class WatchBody(BaseModel):
    make: str
    model: str = ""
    year: Optional[int] = None


# ── Yad2 Watch reference data (user-facing) ──────────────────────────────────

@api.get("/api/watches/makes")
async def user_watch_makes(_: dict = Depends(_get_user)):
    from src import yad2 as _yad2
    return sorted(_yad2._MAKES.keys())


@api.get("/api/watches/models")
async def user_watch_models(make: str = "", _: dict = Depends(_get_user)):
    from src import yad2 as _yad2
    mid = _yad2._manufacturer_id(make)
    if not mid:
        return []
    models_dict = _yad2._MODEL_LOOKUP.get(mid, {})
    seen_ids: dict[int, str] = {}
    for name, model_id in models_dict.items():
        if model_id not in seen_ids:
            seen_ids[model_id] = name
        else:
            existing = seen_ids[model_id]
            if len(name) < len(existing) or (any(c.isupper() for c in name) and not any(c.isupper() for c in existing)):
                seen_ids[model_id] = name
    return sorted(set(seen_ids.values()))


# ── Yad2 Watches (User) ─────────────────────────────────────────────────────

async def _check_watch_access(user: dict) -> bool:
    return await feature_open(int(user["id"]), "yad2_watch")


@api.get("/api/user/watches")
async def user_get_watches(user: dict = Depends(_get_user)):
    from src.yad2_watcher import get_user_watches
    if not await _check_watch_access(user):
        raise HTTPException(status_code=403, detail="אין גישה לפיצ'ר המעקב")
    return await get_user_watches(int(user["id"]))


@api.post("/api/user/watches")
async def user_create_watch(body: WatchBody, user: dict = Depends(_get_user)):
    from src.yad2_watcher import create_watch
    if not await _check_watch_access(user):
        raise HTTPException(status_code=403, detail="אין גישה לפיצ'ר המעקב")
    try:
        return await create_watch(int(user["id"]), body.make.strip(), body.model.strip(), body.year)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@api.delete("/api/user/watches/{watch_id}")
async def user_delete_watch(watch_id: int, user: dict = Depends(_get_user)):
    from src.yad2_watcher import delete_watch
    await delete_watch(watch_id, int(user["id"]))
    return {"ok": True}


@api.patch("/api/user/watches/{watch_id}/toggle")
async def user_toggle_watch(watch_id: int, user: dict = Depends(_get_user)):
    from src.yad2_watcher import get_user_watches, toggle_watch
    user_id = int(user["id"])
    watches = await get_user_watches(user_id)
    w = next((x for x in watches if x["id"] == watch_id), None)
    if not w:
        raise HTTPException(status_code=404)
    await toggle_watch(watch_id, user_id, not w["active"])
    return {"ok": True}


# ── Plate watches (follow one vehicle; Premium, same gate as Yad2 alerts) ────
class PlateWatchBody(BaseModel):
    plate: str


@api.get("/api/user/plate-watches")
async def user_get_plate_watches(user: dict = Depends(_get_user)):
    from src import plate_watch as _pw
    if not await _check_watch_access(user):
        raise HTTPException(status_code=403, detail="אין גישה לפיצ'ר המעקב")
    return await _pw.list_watches(int(user["id"]))


@api.post("/api/user/plate-watches")
async def user_create_plate_watch(body: PlateWatchBody, user: dict = Depends(_get_user)):
    from src import plate_watch as _pw
    from src.api.gov_api import fetch_vehicle_data
    from src.cache import cache
    if not await _check_watch_access(user):
        raise HTTPException(status_code=403, detail="אין גישה לפיצ'ר המעקב")
    await _ensure_not_maintenance(user)
    uid = int(user["id"])
    plate = await _resolve_plate(body.plate)
    if not await _pw.get_watch(uid, plate) and await _pw.count_active(uid) >= _pw.MAX_PLATE_WATCHES:
        raise HTTPException(status_code=400, detail="הגעת למספר המעקבים המקסימלי")
    record = cache.get(plate)
    if record is None:
        record = await fetch_vehicle_data(plate)
        if record:
            cache.set(plate, record)
    if not record:
        raise HTTPException(status_code=404, detail="רכב לא נמצא")
    watch = await _pw.add_watch(uid, plate, record)
    return {k: v for k, v in watch.items() if k != "snapshot"}


@api.delete("/api/user/plate-watches/{watch_id}")
async def user_delete_plate_watch(watch_id: int, user: dict = Depends(_get_user)):
    from src import plate_watch as _pw
    if not await _pw.delete_watch(watch_id, int(user["id"])):
        raise HTTPException(status_code=404)
    return {"ok": True}


# ── Yad2 Watches (Admin) ────────────────────────────────────────────────────


@api.get("/api/admin/watches")
async def admin_get_watches(_: dict = Depends(_require_admin)):
    from src.yad2_watcher import get_user_watches
    return await get_user_watches(ADMIN_ID)


@api.post("/api/admin/watches")
async def admin_create_watch(body: WatchBody, _: dict = Depends(_require_admin)):
    from src.yad2_watcher import create_watch
    try:
        return await create_watch(ADMIN_ID, body.make.strip(), body.model.strip(), body.year)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@api.delete("/api/admin/watches/{watch_id}")
async def admin_delete_watch(watch_id: int, _: dict = Depends(_require_admin)):
    from src.yad2_watcher import delete_watch
    await delete_watch(watch_id, ADMIN_ID)
    return {"ok": True}


@api.patch("/api/admin/watches/{watch_id}/toggle")
async def admin_toggle_watch_endpoint(watch_id: int, _: dict = Depends(_require_admin)):
    from src.yad2_watcher import get_user_watches, toggle_watch
    watches = await get_user_watches(ADMIN_ID)
    w = next((x for x in watches if x["id"] == watch_id), None)
    if not w:
        raise HTTPException(status_code=404)
    await toggle_watch(watch_id, ADMIN_ID, not w["active"])
    return {"ok": True}


@api.get("/api/admin/watches/makes")
async def admin_watches_makes(_: dict = Depends(_require_admin)):
    from src import yad2 as _yad2
    makes = sorted(_yad2._MAKES.keys())
    return makes


@api.get("/api/admin/watches/models")
async def admin_watches_models(make: str = "", _: dict = Depends(_require_admin)):
    from src import yad2 as _yad2
    mid = _yad2._manufacturer_id(make)
    if not mid:
        return []
    models_dict = _yad2._MODEL_LOOKUP.get(mid, {})
    # Deduplicate by model_id, keep the shortest/cleanest name
    seen_ids: dict[int, str] = {}
    for name, model_id in models_dict.items():
        # Skip names that look like normalized/lowercased versions — prefer ones with uppercase or Hebrew chars
        if model_id not in seen_ids:
            seen_ids[model_id] = name
        else:
            existing = seen_ids[model_id]
            # Prefer original Hebrew/mixed case names over fully lowercase
            if len(name) < len(existing) or (any(c.isupper() for c in name) and not any(c.isupper() for c in existing)):
                seen_ids[model_id] = name
    models = sorted(set(seen_ids.values()))
    return models


@api.get("/api/admin/watches/preview")
async def admin_watches_preview(make: str = "", model: str = "", year: Optional[int] = None, _: dict = Depends(_require_admin)):
    from src import yad2 as _yad2
    if not make:
        raise HTTPException(status_code=400, detail="make required")
    try:
        listings = await asyncio.get_event_loop().run_in_executor(
            None, lambda: _yad2.fetch_listings(make, model, year)
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))
    search_url = _yad2.build_search_url(make, model or "", year)
    return {"items": listings[:5], "total": len(listings), "search_url": search_url}



@api.get("/api/version")
async def get_version():
    return JSONResponse(content={"version": APP_VERSION}, headers={"Cache-Control": "no-store"})


# ── Serve React SPA (must be last) ──────────────────────────────────────────
_DIST = os.path.join(os.path.dirname(__file__), "webapp", "dist")

api.mount("/uploads", StaticFiles(directory=_UPLOADS_DIR), name="uploads")

_NOT_FOUND_HTML = """<!doctype html>
<html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>404 - הדף לא נמצא</title>
<style>
:root{--bg:#f4f6fb;--fg:#0f172a;--mut:#64748b;--ac:#2563eb}
@media (prefers-color-scheme:dark){:root{--bg:#0b1220;--fg:#e5e7eb;--mut:#94a3b8;--ac:#60a5fa}}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:var(--bg);color:var(--fg);font-family:system-ui,-apple-system,"Segoe UI",Heebo,sans-serif;text-align:center;padding:16px;box-sizing:border-box}
h1{font-size:72px;margin:0;color:var(--ac)}p{color:var(--mut);margin:8px 0 24px}
a{display:inline-block;background:var(--ac);color:#fff;text-decoration:none;padding:12px 28px;border-radius:14px;font-weight:600}
</style></head><body><main><div style="font-size:48px">🚗</div><h1>404</h1>
<p>הדף שחיפשת לא נמצא</p><a href="/">חזרה לדף הבית</a></main></body></html>"""

if os.path.isdir(_DIST):
    api.mount("/assets", StaticFiles(directory=os.path.join(_DIST, "assets")), name="assets")

    @api.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        if full_path not in ("", "index.html"):
            # The SPA has no client-side routes: anything but "/" is a static
            # file from dist (public assets) or a real 404.
            candidate = os.path.realpath(os.path.join(_DIST, full_path))
            if candidate.startswith(os.path.realpath(_DIST) + os.sep) and os.path.isfile(candidate):
                return FileResponse(candidate)
            return HTMLResponse(_NOT_FOUND_HTML, status_code=404, headers={"Cache-Control": "no-store"})
        # index.html must never be cached — it references the current
        # content-hashed JS/CSS bundle. A cached stale index.html is what
        # causes clients to keep running an old build after a deploy.
        return FileResponse(
            os.path.join(_DIST, "index.html"),
            headers={"Cache-Control": "no-store, must-revalidate"},
        )
