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
