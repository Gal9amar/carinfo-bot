"""Licence fee, running cost per km, annual ownership cost, and a ready-made
sale ad — all derived from the registry record we already fetched.

Licence fee: official Ministry of Transport table in force from 1 Apr 2026
(7 price groups x 4 model-year tiers) + 135 ILS broadcasting add-on.
Group comes from WLTP ``kvuzat_agra_cd`` when present, else from the importer
list price against the thresholds of the first-registration year.

Energy prices are dated constants (update monthly): petrol 95 self-service
Jan 2027, home electricity Jan 2027. Consumption is derived from WLTP CO2
(petrol 23.2 g/km per L/100km, diesel 26.5); EVs use a labelled estimate.
Everything here is an estimate and is presented as one.
"""
from __future__ import annotations

from datetime import date

# group -> (2024-2026, 2021-2023, 2017-2020, <=2016)  [official, 1 Apr 2026]
FEE_TABLE = {
    1: (1266, 1109, 972, 849),
    2: (1610, 1404, 1230, 1076),
    3: (1941, 1698, 1487, 1297),
    4: (2315, 1968, 1674, 1422),
    5: (2651, 2184, 1802, 1490),
    6: (3764, 2823, 2117, 1585),
    7: (5364, 3753, 2627, 1840),
}
BROADCAST_ADDON = 135
# max list price per group 1..6 by first-registration year band
_GROUP_CAPS = (
    (2026, (117000, 141000, 167000, 188000, 244000, 347000)),
    (2025, (114000, 138000, 162000, 183000, 238000, 338000)),
    (2024, (111000, 135000, 159000, 179000, 232000, 330000)),
    (2022, (106000, 128000, 151000, 170000, 221000, 314000)),
    (2017, (101000, 122000, 144000, 162000, 210000, 299000)),
)
TEST_FEE = 126          # annual test, private car (approx., Jun 2026)
TEST_FEE_EV = 106
PETROL_PRICE = 7.77     # ILS/litre, 95 self-service, Jan 2027
DIESEL_PRICE = 7.90     # ILS/litre, estimate (unregulated)
ELECTRICITY_PRICE = 0.6464   # ILS/kWh home, Jan 2027
FAST_CHARGE_PRICE = 2.20     # ILS/kWh public fast charge, example
EV_KWH_PER_100KM = 17.0      # labelled estimate when no better figure
DEFAULT_ANNUAL_KM = 15000


def _num(value):
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _year_of(record: dict) -> int | None:
    for key in ("shnat_yitzur",):
        y = _num(record.get(key))
        if y:
            return int(y)
    for key in ("moed_aliya_lakvish", "rishum_rishon_dt", "taarich_rishum"):
        raw = str(record.get(key) or "")
        if len(raw) >= 4 and raw[:4].isdigit():
            return int(raw[:4])
    return None


def _fuel(record: dict) -> str:
    w = record.get("_wltp") or {}
    return str(record.get("sug_delek_nm") or w.get("delek_nm") or w.get("sug_delek_nm") or "")


def is_electric(record: dict) -> bool:
    fuel = _fuel(record)
    return "חשמל" in fuel and "היבריד" not in fuel and "פלאג" not in fuel


def licence_group(record: dict) -> int | None:
    w = record.get("_wltp") or {}
    grp = _num(w.get("kvuzat_agra_cd"))
    if grp and 1 <= int(grp) <= 7:
        return int(grp)
    price = _num(record.get("_importer_price"))
    if not price:
        return None
    year = _year_of(record) or date.today().year
    caps = None
    for from_year, band in _GROUP_CAPS:
        if year >= from_year:
            caps = band
            break
    if caps is None:            # registered before 2017: oldest band is the closest guide
        caps = _GROUP_CAPS[-1][1]
    for i, cap in enumerate(caps, start=1):
        if price <= cap:
            return i
    return 7


def _tier(year: int) -> int:
    if year >= 2024:
        return 0
    if year >= 2021:
        return 1
    if year >= 2017:
        return 2
    return 3


def licence_fee(record: dict) -> dict | None:
    group = licence_group(record)
    year = _year_of(record)
    if not group or not year:
        return None
    tier = _tier(year)
    fee = FEE_TABLE[group][tier]
    next_fee = FEE_TABLE[group][tier + 1] if tier < 3 else None
    return {
        "group": group,
        "fee": fee,
        "broadcast_addon": BROADCAST_ADDON,
        "total": fee + BROADCAST_ADDON,
        "next_tier_fee": (next_fee + BROADCAST_ADDON) if next_fee else None,
        "table_from": "2026-04-01",
    }


def consumption(record: dict) -> dict | None:
    """Energy use per 100 km: litres (from CO2) or kWh (EV estimate)."""
    fuel = _fuel(record)
    if is_electric(record):
        return {"kind": "kwh", "per_100km": EV_KWH_PER_100KM, "estimated": True}
    w = record.get("_wltp") or {}
    co2 = _num(w.get("CO2_WLTP")) or _num(w.get("kamut_CO2"))
    if not co2 or co2 <= 0:
        return None
    factor = 26.5 if "דיזל" in fuel else 23.2
    return {"kind": "litre", "per_100km": round(co2 / factor, 1), "estimated": False,
            "fuel": "diesel" if "דיזל" in fuel else "petrol"}


def running_costs(record: dict, annual_km: int = DEFAULT_ANNUAL_KM) -> dict | None:
    """Fee + test + energy: per km, per year, per month. Estimate, labelled."""
    fee = licence_fee(record)
    cons = consumption(record)
    if not fee and not cons:
        return None
    out: dict = {"annual_km": annual_km}
    if fee:
        out["licence"] = fee
    test_fee = TEST_FEE_EV if is_electric(record) else TEST_FEE
    out["test_fee"] = test_fee
    annual_energy = None
    if cons:
        if cons["kind"] == "kwh":
            home_km = cons["per_100km"] / 100 * ELECTRICITY_PRICE
            fast_km = cons["per_100km"] / 100 * FAST_CHARGE_PRICE
            out["energy"] = {
                **cons, "price": ELECTRICITY_PRICE, "unit": "קוט״ש",
                "cost_per_km": round(home_km, 2),
                "fast_cost_per_km": round(fast_km, 2),
                "annual": round(home_km * annual_km),
            }
            annual_energy = out["energy"]["annual"]
        else:
            price = DIESEL_PRICE if cons["fuel"] == "diesel" else PETROL_PRICE
            per_km = cons["per_100km"] / 100 * price
            out["energy"] = {
                **cons, "price": price, "unit": "ליטר",
                "cost_per_km": round(per_km, 2),
                "annual": round(per_km * annual_km),
            }
            annual_energy = out["energy"]["annual"]
    if fee and annual_energy is not None:
        annual_total = fee["total"] + test_fee + annual_energy
        out["annual_total"] = annual_total
        out["monthly_total"] = round(annual_total / 12)
    return out


def _fmt_date(raw) -> str:
    s = str(raw or "")[:10]
    parts = s.split("-")
    if len(parts) == 3 and len(parts[0]) == 4:
        return f"{parts[2]}/{parts[1]}/{parts[0]}"
    return s


def sale_ad(record: dict, recommended_price: int | None = None) -> str:
    """Ready-to-paste Hebrew sale ad from registry facts only — nothing invented."""
    w = record.get("_wltp") or {}
    make = record.get("tozeret_nm") or w.get("tozeret_nm") or ""
    model = record.get("kinuy_mishari") or w.get("kinuy_mishari") or record.get("degem_nm") or ""
    year = _year_of(record)
    lines = [f"🚗 למכירה: {make} {model} {year or ''}".strip(), ""]
    facts = []
    ownership = record.get("_ownership") or []
    if ownership:
        facts.append(f"✋ יד {len(ownership)}")
        types = [str(o.get("baalut") or o.get("sug_baalut") or "") for o in ownership]
        if types and all("פרטי" in t for t in types if t):
            facts.append("בעלות פרטית לאורך כל הדרך")
    km = _num(record.get("kilometer_test_aharon"))
    if km:
        facts.append(f"🛣 {int(km):,} ק״מ (מהטסט האחרון)")
    if record.get("tokef_dt"):
        facts.append(f"✅ טסט בתוקף עד {_fmt_date(record['tokef_dt'])}")
    if record.get("tzeva_rechev"):
        facts.append(f"🎨 צבע {record['tzeva_rechev']}")
    fuel = _fuel(record)
    if fuel:
        facts.append(f"⛽ {fuel}")
    auto = str(w.get("automatic_ind") or "")
    if auto in ("1", "0"):
        facts.append("⚙️ גיר אוטומטי" if auto == "1" else "⚙️ גיר ידני")
    hp = _num(w.get("koah_sus"))
    if hp:
        facts.append(f"🐎 {int(hp)} כ״ס")
    seats = _num(w.get("mispar_moshavim"))
    if seats:
        facts.append(f"💺 {int(seats)} מקומות")
    recalls = record.get("_recalls") or []
    if record.get("_recalls_by_plate") and not recalls:
        facts.append("🔧 אין ריקולים פתוחים")
    elif recalls:
        facts.append(f"🔧 {len(recalls)} ריקול/ים פתוח/ים לטיפול במוסך היבואן (ללא עלות)")
    lines += facts
    lines.append("")
    if recommended_price:
        lines.append(f"💰 מחיר מבוקש: ₪{int(recommended_price):,}")
    else:
        lines.append("💰 מחיר: __________ ₪")
    lines.append("📞 לפרטים: __________")
    lines.append("")
    lines.append("הנתונים מתוך מרשם משרד התחבורה. מוזמנים לבדוק את הרכב בעצמכם לפני הקנייה 🙂")
    return "\n".join(lines)
