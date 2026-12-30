"""Smoke tests for plate watch, price history, VIN and error alerts.

Stdlib unittest only (no new dependency). DB tests run against a throwaway
local file DB (TURSO_DATABASE_URL=file:...) — never the production Turso.
Run: python -m unittest discover -s tests -v
"""
import asyncio
import os
import tempfile
import unittest

# Must be set before src.db is imported (it reads the env at import time).
_tmp = tempfile.mkdtemp(prefix="carinfo-tests-")
os.environ["TURSO_DATABASE_URL"] = f"file:{_tmp}/test.db"
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")

from src.api.gov_api import is_vin, normalize_vin          # noqa: E402
from src import error_alerts, plate_watch, price_history   # noqa: E402


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


RECORD = {
    "mispar_rechev": 1234567, "tozeret_nm": "קיה", "kinuy_mishari": "פיקנטו",
    "shnat_yitzur": 2020, "baalut": "פרטי", "tokef_dt": "2027-01-01",
    "mivchan_acharon_dt": "2026-01-01", "kilometer_test_aharon": 50000,
    "tzeva_rechev": "לבן", "_ownership": [{"baalut_dt": "2020-01-01", "baalut": "פרטי"}],
    "_recalls": [], "_recalls_by_plate": True,
}


class VinTest(unittest.TestCase):
    def test_valid_vin(self):
        self.assertTrue(is_vin("JSARZC83S00250180"))
        self.assertTrue(is_vin("jsarzc83s00250180"))
        self.assertTrue(is_vin("JSAR-ZC83S-00250180"))

    def test_invalid(self):
        self.assertFalse(is_vin("1234567"))            # a plate is not a VIN
        self.assertFalse(is_vin("JSARZC83S0025018"))   # 16 chars
        self.assertFalse(is_vin("ISARZC83S00250180"))  # I is not in the VIN alphabet
        self.assertFalse(is_vin(""))

    def test_normalize(self):
        self.assertEqual(normalize_vin(" jsar-zc83s 00250180 "), "JSARZC83S00250180")


class PlateWatchDiffTest(unittest.TestCase):
    def test_no_change(self):
        snap = plate_watch.snapshot_of(RECORD)
        self.assertEqual(plate_watch.diff_snapshots(snap, dict(snap)), [])

    def test_ownership_and_test_change(self):
        old = plate_watch.snapshot_of(RECORD)
        new = dict(old, owners=2, tokef_dt="2028-01-01")
        lines = plate_watch.diff_snapshots(old, new)
        self.assertEqual(len(lines), 2)

    def test_km_drop_flagged(self):
        old = plate_watch.snapshot_of(RECORD)
        lines = plate_watch.diff_snapshots(old, dict(old, km=40000))
        self.assertTrue(any("ירד" in line for line in lines))

    def test_unknown_to_known_is_not_a_change(self):
        old = plate_watch.snapshot_of({**RECORD, "_ownership": [], "kilometer_test_aharon": None})
        new = plate_watch.snapshot_of(RECORD)
        self.assertEqual(plate_watch.diff_snapshots(old, new), [])


class PlateWatchDbTest(unittest.TestCase):
    def test_add_and_run_checks(self):
        async def scenario():
            await plate_watch.init_plate_watch()
            watch = await plate_watch.add_watch(111, "1234567", RECORD)
            self.assertEqual(watch["label"], "קיה פיקנטו 2020")
            self.assertEqual(await plate_watch.count_active(111), 1)

            sent = []

            async def send(w, lines):
                sent.append((w["plate"], lines))
                return True

            async def fetch_same(plate):
                return RECORD

            self.assertEqual(await plate_watch.run_checks(send, fetch_same), 0)
            self.assertEqual(sent, [])

            changed = {**RECORD, "tokef_dt": "2028-06-01",
                       "_ownership": RECORD["_ownership"] + [{"baalut_dt": "2026-12-01", "baalut": "פרטי"}]}

            async def fetch_changed(plate):
                return changed

            self.assertEqual(await plate_watch.run_checks(send, fetch_changed), 1)
            self.assertEqual(len(sent[0][1]), 2)
            # Baseline moved: the same data does not alert again.
            self.assertEqual(await plate_watch.run_checks(send, fetch_changed), 0)

            self.assertTrue(await plate_watch.delete_watch(watch["id"], 111))
            self.assertEqual(await plate_watch.count_active(111), 0)

        run(scenario())


class PriceHistoryTest(unittest.TestCase):
    def test_trend_needs_span(self):
        self.assertIsNone(price_history.trend_from_points(
            [{"date": "2026-12-01", "median": 50000, "listings": 10}]))
        self.assertIsNone(price_history.trend_from_points([
            {"date": "2026-12-01", "median": 50000, "listings": 10},
            {"date": "2026-12-03", "median": 49000, "listings": 10},
        ]))

    def test_trend_change(self):
        trend = price_history.trend_from_points([
            {"date": "2026-09-01", "median": 60000, "listings": 10},
            {"date": "2026-10-01", "median": 57000, "listings": 10},
            {"date": "2026-12-01", "median": 54000, "listings": 10},
        ])
        self.assertIsNotNone(trend)
        self.assertEqual(trend["change_90d"]["pct"], -10.0)
        self.assertIn("ירד 10%", price_history.trend_text(trend))

    def test_record_and_read(self):
        async def scenario():
            await price_history.init_price_history()
            await price_history.record_snapshot("קיה", "פיקנטו", 2020,
                                                {"median": 50000, "avg": 51000, "count": 12})
            # Too few listings: not recorded.
            await price_history.record_snapshot("קיה", "ריו", 2020,
                                                {"median": 50000, "count": 1})
            from src.db import execute
            r = await execute("SELECT make, median FROM yad2_price_history")
            self.assertEqual([(row[0], row[1]) for row in r.rows], [("קיה", 50000)])
            # One day of history is not a trend yet.
            self.assertIsNone(await price_history.get_trend("קיה", "פיקנטו", 2020))

        run(scenario())


class ErrorAlertsTest(unittest.TestCase):
    def test_sanitize_secrets(self):
        text = error_alerts.sanitize("failed token=abc123secret https://x?api_key=zzz999")
        self.assertNotIn("abc123secret", text)
        self.assertNotIn("zzz999", text)

    def test_throttle(self):
        error_alerts._last_sent.clear()
        self.assertTrue(error_alerts.should_alert("sig", now=1000.0))
        self.assertFalse(error_alerts.should_alert("sig", now=2000.0))
        self.assertTrue(error_alerts.should_alert("sig", now=1000.0 + 3601))
        self.assertTrue(error_alerts.should_alert("other", now=2000.0))

    def test_format_alert(self):
        error_alerts._last_sent.clear()
        text = error_alerts.format_alert("api GET /x", ValueError("boom token=secretvalue"))
        self.assertIn("ValueError", text)
        self.assertNotIn("secretvalue", text)
        self.assertIsNone(error_alerts.format_alert("api GET /x", ValueError("boom token=secretvalue")))


if __name__ == "__main__":
    unittest.main()


class MirrorRefusalReasonTests(unittest.TestCase):
    def test_consent_vs_blocked(self):
        from src.mirror import describe_api_call
        self.assertEqual(
            describe_api_call("GET", "/api/vehicle/76909002", 403, "consent_required"),
            "🔒 חיפוש לוחית 76909002 נדחה — לא אישר תנאי שימוש")
        self.assertEqual(
            describe_api_call("GET", "/api/vehicle/76909002", 403, "quota_exceeded"),
            "🔒 חיפוש לוחית 76909002 נדחה — משתמש חסום")
        self.assertEqual(
            describe_api_call("GET", "/api/vehicle/76909002", 403),
            "🔒 חיפוש לוחית 76909002 נדחה")
        self.assertEqual(
            describe_api_call("GET", "/api/vehicle/76909002", 200, "consent_required"),
            "🔍 חיפש לוחית 76909002")


class TursoHttpTransportTests(unittest.TestCase):
    def test_encode_decode_roundtrip(self):
        from src.db import _encode_value, _decode_value
        for v in [None, 0, 42, -7, 3.5, "שלום", b"\x00\x01"]:
            self.assertEqual(_decode_value(_encode_value(v)), v)
        self.assertEqual(_encode_value(True), {"type": "integer", "value": "1"})

    def test_http_base(self):
        import os
        from unittest import mock
        import src.db as db
        with mock.patch.object(db, "_URL", "libsql://x.turso.io"), \
             mock.patch.object(db, "_TOKEN", "t"), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DB_TRANSPORT", None)
            self.assertEqual(db._http_base(), "https://x.turso.io")
            os.environ["DB_TRANSPORT"] = "libsql"
            self.assertEqual(db._http_base(), "")
            os.environ.pop("DB_TRANSPORT", None)
        with mock.patch.object(db, "_URL", "file:local.db"), \
             mock.patch.object(db, "_TOKEN", ""):
            self.assertEqual(db._http_base(), "")

    def test_pipeline_parsing_and_sql_error(self):
        import asyncio
        from unittest import mock
        import src.db as db

        class FakeResp:
            status_code = 200
            def __init__(self, payload): self._p = payload
            def json(self): return self._p

        class FakeClient:
            def __init__(self, payload): self._p = payload; self.sent = None
            async def post(self, path, json):
                self.sent = (path, json)
                return FakeResp(self._p)

        ok_payload = {"results": [
            {"type": "ok", "response": {"type": "execute", "result": {
                "cols": [{"name": "id"}, {"name": "name"}],
                "rows": [[{"type": "integer", "value": "7"}, {"type": "text", "value": "גל"}],
                         [{"type": "null"}, {"type": "float", "value": 1.5}]],
            }}},
            {"type": "ok", "response": {"type": "close"}},
        ]}
        fake = FakeClient(ok_payload)
        with mock.patch.object(db, "_get_http_client", return_value=fake):
            out = asyncio.run(db._pipeline([("SELECT id, name FROM t WHERE x=?", (7,))]))
        self.assertEqual(out[0].rows, [(7, "גל"), (None, 1.5)])
        self.assertEqual([c.name for c in out[0].columns], ["id", "name"])
        self.assertEqual(fake.sent[0], "/v2/pipeline")
        self.assertEqual(fake.sent[1]["requests"][0]["stmt"]["args"],
                         [{"type": "integer", "value": "7"}])
        self.assertEqual(fake.sent[1]["requests"][-1], {"type": "close"})

        err_payload = {"results": [{"type": "error", "error": {"message": "no such table: x"}}]}
        with mock.patch.object(db, "_get_http_client", return_value=FakeClient(err_payload)):
            with self.assertRaises(RuntimeError):
                asyncio.run(db._pipeline([("SELECT * FROM x", ())]))

        class BoomClient:
            async def post(self, path, json): raise ConnectionError("down")
        with mock.patch.object(db, "_get_http_client", return_value=BoomClient()):
            with self.assertRaises(db._TransportError):
                asyncio.run(db._pipeline([("SELECT 1", ())]))


class UnreachableClassifyTests(unittest.TestCase):
    def test_permanent_reasons(self):
        from src.unreachable import classify_error
        self.assertEqual(classify_error(Exception("Forbidden: bot was blocked by the user")), "blocked_bot")
        self.assertEqual(classify_error(Exception("Bad Request: chat not found")), "chat_not_found")
        self.assertEqual(classify_error(Exception("Forbidden: user is deactivated")), "deactivated")
        self.assertEqual(
            classify_error(Exception("Forbidden: bot can't initiate conversation with a user")),
            "never_started")

    def test_transient_not_recorded(self):
        from src.unreachable import classify_error
        self.assertIsNone(classify_error(Exception("Flood control exceeded. Retry in 12 seconds")))
        self.assertIsNone(classify_error(Exception("Timed out")))


class CostsTests(unittest.TestCase):
    REC = {"shnat_yitzur": 2022, "sug_delek_nm": "בנזין",
           "_wltp": {"kvuzat_agra_cd": 3, "CO2_WLTP": 140, "automatic_ind": "1", "koah_sus": 150},
           "tozeret_nm": "טויוטה", "kinuy_mishari": "קורולה",
           "kilometer_test_aharon": 85000, "tokef_dt": "2027-05-01",
           "tzeva_rechev": "לבן", "_ownership": [{"baalut": "פרטי"}],
           "_recalls": [], "_recalls_by_plate": True}

    def test_licence_fee_official_table(self):
        from src.costs import licence_fee
        fee = licence_fee(self.REC)   # group 3, 2021-2023 tier: 1698 + 135
        self.assertEqual(fee["total"], 1833)
        self.assertEqual(fee["next_tier_fee"], 1487 + 135)

    def test_group_from_importer_price(self):
        from src.costs import licence_group
        rec = {"shnat_yitzur": 2026, "_importer_price": 150000}
        self.assertEqual(licence_group(rec), 3)   # 141k-167k in 2026

    def test_running_costs_petrol_and_ev(self):
        from src.costs import running_costs
        c = running_costs(self.REC)
        self.assertEqual(c["energy"]["per_100km"], 6.0)        # 140/23.2
        self.assertEqual(c["annual_total"],
                         c["licence"]["total"] + c["test_fee"] + c["energy"]["annual"])
        ev = running_costs({"shnat_yitzur": 2025, "sug_delek_nm": "חשמל",
                            "_wltp": {"kvuzat_agra_cd": 5}})
        self.assertEqual(ev["energy"]["kind"], "kwh")
        self.assertLess(ev["energy"]["cost_per_km"], 0.2)

    def test_sale_ad_facts_only(self):
        from src.costs import sale_ad
        ad = sale_ad(self.REC, 95000)
        self.assertIn("טויוטה קורולה 2022", ad)
        self.assertIn("₪95,000", ad)
        self.assertIn("אין ריקולים פתוחים", ad)
        self.assertNotIn("מטופל", ad)   # nothing invented
