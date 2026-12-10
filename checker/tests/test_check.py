"""Tests for the alert checker. Run: python -m unittest discover checker/tests"""

import base64
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import check  # noqa: E402

HERE = os.path.dirname(__file__)
with open(os.path.join(HERE, "sample_sightings.json"), encoding="utf-8") as f:
    SAMPLE = json.load(f)

with open(os.path.join(HERE, "sample_detections.json"), encoding="utf-8") as f:
    DETECTIONS = check.parse_detections(json.load(f))

PREFS = dict(check.DEFAULT_PREFS)


def at(ts):
    return check.parse_time(ts)


def upto(ts):
    """The sample as the API would have returned it at time ts."""
    return [s for s in SAMPLE if s["created"] <= ts]


def sighting(sid, created, lat, lon, note, kind="Orca"):
    return {"entry_id": sid, "created": created, "latitude": lat, "longitude": lon, "data_source_comments": note, "type": kind}


class Heading(unittest.TestCase):
    def test_abbreviations(self):
        self.assertEqual(check.heading_of("K pod SB mid channel"), 180)
        self.assertEqual(check.heading_of("Orcas NB quickly"), 0)
        self.assertEqual(check.heading_of("Ls SE bound past Point No Point"), 135)
        self.assertEqual(check.heading_of("Js ESE bound here, Ks and Ls SB"), 112.5)

    def test_words(self):
        self.assertEqual(check.heading_of("J pod southbound on Skunk Bay weather cam"), 180)
        self.assertEqual(check.heading_of("Js and Ks headed northeast"), 45)
        self.assertEqual(check.heading_of("large group heading northeast ish"), 45)
        self.assertEqual(check.heading_of("Orcas north bound"), 0)

    def test_none(self):
        self.assertIsNone(check.heading_of("SRKWs milling, resting"))
        self.assertIsNone(check.heading_of("Spread along the cliffs, Js and Ks"))
        self.assertIsNone(check.heading_of(""))

    def test_first_direction_wins(self):
        self.assertEqual(check.heading_of("leaders southbound here, trailers northbound"), 180)


class Geometry(unittest.TestCase):
    def test_distance(self):
        # Kingston ferry terminal is about 7.5 km WNW of Edmonds.
        a = check.assess({"latitude": 47.796, "longitude": -122.496, "data_source_comments": ""}, PREFS)
        self.assertAlmostEqual(a["dist"], 8.4, delta=0.6)
        self.assertEqual(check.compass_name(a["bearing"]), "W")

    def test_approach_from_north(self):
        # 20 km north of Edmonds, southbound: should pass right by.
        s = {"latitude": PREFS["lat"] + 0.18, "longitude": PREFS["lon"] - 0.02, "data_source_comments": "SB"}
        a = check.assess(s, PREFS)
        self.assertIsNotNone(a["approach"])
        self.assertLess(a["approach"]["cross"], 3)
        self.assertAlmostEqual(a["approach"]["eta_min"], 20 / check.SPEED_KMH * 60, delta=15)

    def test_moving_away(self):
        s = {"latitude": PREFS["lat"] + 0.18, "longitude": PREFS["lon"], "data_source_comments": "NB"}
        self.assertIsNone(check.assess(s, PREFS)["approach"])


class Decide(unittest.TestCase):
    def test_real_encounter_alerts_then_throttles(self):
        # 2026-11-23: K pod southbound past Edmonds through the afternoon (UTC times).
        state = {}
        p = check.decide(upto("2026-11-23 22:58:00"), PREFS, state, at("2026-11-23 22:58:00"))
        self.assertIsNotNone(p)
        self.assertIn("near Edmonds now", p["title"])
        self.assertIn("K pod SB W of Edmonds", p["body"])
        self.assertIn("2 min ago", p["body"])

        # Ten minutes later a new report arrives, but it's too soon to buzz again.
        self.assertIsNone(check.decide(upto("2026-11-23 23:16:00"), PREFS, state, at("2026-11-23 23:16:00")))
        # After the repeat window, a fresh report gives a "still near" update.
        p = check.decide(upto("2026-11-23 23:45:00"), PREFS, state, at("2026-11-23 23:45:00"))
        self.assertIsNotNone(p)
        self.assertIn("still near", p["title"])

    def test_updates_off(self):
        prefs = dict(PREFS, repeat_min=0)
        state = {}
        self.assertIsNotNone(check.decide(upto("2026-11-23 22:58:00"), prefs, state, at("2026-11-23 22:58:00")))
        self.assertIsNone(check.decide(upto("2026-11-23 23:45:00"), prefs, state, at("2026-11-23 23:45:00")))

    def test_stale_reports_ignored(self):
        state = {}
        # A day after the last report nothing is fresh.
        self.assertIsNone(check.decide(SAMPLE, PREFS, state, at("2026-11-27 18:00:00")))

    def test_approaching(self):
        state = {}
        data = [sighting("a", "2026-11-20 19:20:00", 47.95, -122.42, "J pod southbound on Skunk Bay weather cam")]
        p = check.decide(data, PREFS, state, at("2026-11-20 19:25:00"))
        self.assertIsNotNone(p)
        self.assertIn("heading toward Edmonds", p["title"])
        self.assertIn("heading S", p["body"])

    def test_approach_alert_off(self):
        data = [sighting("a", "2026-11-20 19:20:00", 47.95, -122.42, "J pod southbound")]
        prefs = dict(PREFS, approaching=False)
        self.assertIsNone(check.decide(data, prefs, {}, at("2026-11-20 19:25:00")))

    def test_species_filter(self):
        data = [sighting("g", "2026-11-22 18:19:00", 47.81, -122.40, "Gray whale northbound", "Gray Whale")]
        self.assertIsNone(check.decide(data, dict(PREFS, species=["orca"]), {}, at("2026-11-22 18:25:00")))
        p = check.decide(data, PREFS, {}, at("2026-11-22 18:25:00"))
        self.assertIn("Gray whale", p["title"])

    def test_same_report_never_twice(self):
        data = [sighting("x", "2026-11-22 18:00:00", 47.81, -122.40, "Orcas")]
        state = {}
        self.assertIsNotNone(check.decide(data, PREFS, state, at("2026-11-22 18:05:00")))
        self.assertIsNone(check.decide(data, PREFS, state, at("2026-11-22 19:00:00")))

    def test_far_reports_not_stored(self):
        data = [sighting("far", "2026-11-22 18:00:00", 48.5, -123.2, "Humpback at Lime Kiln", "Humpback")]
        state = {}
        self.assertIsNone(check.decide(data, PREFS, state, at("2026-11-22 18:05:00")))
        self.assertEqual(state["seen"], [])

    def test_bad_rows_skipped(self):
        data = [{"entry_id": "b", "created": "nope"}, {"created": "2026-11-22 18:00:00"}]
        self.assertIsNone(check.decide(data, PREFS, {}, at("2026-11-22 18:05:00")))


def heard_upto(ts):
    return [d for d in DETECTIONS if d["t"] <= at(ts)]


class Hydrophones(unittest.TestCase):
    def test_parse(self):
        self.assertGreater(len(DETECTIONS), 50)
        sb = [d for d in DETECTIONS if d["slug"] == "sunset-bay"]
        self.assertTrue(sb)
        self.assertAlmostEqual(sb[0]["lat"], 47.865, delta=0.01)
        self.assertAlmostEqual(sb[0]["lon"], -122.334, delta=0.01)

    def test_calls_before_first_visual_report(self):
        # 2026-11-22: SRKW calls on Sunset Bay from 15:10 UTC; the first visual report near Edmonds was 15:40.
        now = "2026-11-22 15:12:00"
        p = check.decide(upto(now), PREFS, {}, at(now), heard_upto(now))
        self.assertIsNotNone(p)
        self.assertEqual(p["title"], "Whale calls on the Beach Camp at Sunset Bay hydrophone")
        self.assertIn("SRKW", p["body"])
        self.assertIn("#h=sunset-bay", p["url"])

    def test_visual_report_takes_over(self):
        state = {}
        check.decide(upto("2026-11-22 15:12:00"), PREFS, state, at("2026-11-22 15:12:00"), heard_upto("2026-11-22 15:12:00"))
        now = "2026-11-22 15:45:00"
        p = check.decide(upto(now), PREFS, state, at(now), heard_upto(now))
        self.assertIn("near Edmonds now", p["title"])
        # Calls keep coming in, but a near alert was just sent, so no hydrophone alert.
        now = "2026-11-22 16:05:00"
        self.assertIsNone(check.decide(upto(now), PREFS, state, at(now), heard_upto(now)))

    def test_single_report_ignored(self):
        # One lone "clicking, & bubble noises?" report on 2026-11-23.
        now = "2026-11-23 10:55:00"
        self.assertIsNone(check.decide([], PREFS, {}, at(now), heard_upto(now)))

    def test_distant_hydrophone_ignored(self):
        # 2026-11-21 19:20 UTC: L pod on Bush Point, 30 km from Edmonds and across Whidbey.
        now = "2026-11-21 19:20:00"
        self.assertTrue([d for d in heard_upto(now) if d["slug"] == "bush-point" and at(now) - d["t"] < 2700])
        self.assertIsNone(check.decide([], PREFS, {}, at(now), heard_upto(now)))

    def test_off(self):
        now = "2026-11-22 15:12:00"
        self.assertIsNone(check.decide([], dict(PREFS, hydrophones=False), {}, at(now), heard_upto(now)))

    def test_out_of_range(self):
        far = dict(PREFS, lat=48.55, lon=-123.17)  # San Juan Island
        now = "2026-11-22 15:12:00"
        self.assertIsNone(check.decide([], far, {}, at(now), heard_upto(now)))


class Devices(unittest.TestCase):
    SUB = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "x", "auth": "y"}}

    def test_variables(self):
        rec = {"s": self.SUB, "p": {"name": "Edmonds", "lat": 47.81, "lon": -122.39}}
        raw = json.dumps({"DEVICE_ABC": json.dumps(rec), "OTHER": "x", "DEVICE_BAD": "not json"})
        devs = check.parse_var_devices(raw)
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0]["prefs"]["name"], "Edmonds")
        self.assertFalse(devs[0]["roaming"])

    def test_roaming_spot_replaces_home_until_stale(self):
        now = 1_800_000_000
        rec = {"s": self.SUB, "p": {"name": "Edmonds", "lat": 47.81, "lon": -122.39},
               "roam": {"name": "Lime Kiln Point", "lat": 48.516, "lon": -123.151, "at": now - 3600}}
        d = check.device_from(rec, now)
        self.assertTrue(d["roaming"])
        self.assertEqual((d["prefs"]["name"], d["prefs"]["lat"]), ("Lime Kiln Point", 48.516))
        stale = check.device_from(rec, now + check.ROAM_TTL_H * 3600)
        self.assertFalse(stale["roaming"])
        self.assertEqual(stale["prefs"]["name"], "Edmonds")

    def test_variable_wins_over_secret(self):
        code = json.dumps({"s": self.SUB, "p": {"near_km": 5}})
        var = json.dumps({"DEVICE_X": json.dumps({"s": self.SUB, "p": {"near_km": 12}})})
        devs = check.all_devices(code, var)
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0]["prefs"]["near_km"], 12)

    def test_parse_codes(self):
        sub = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "x", "auth": "y"}}
        code = base64.urlsafe_b64encode(json.dumps({"s": sub, "p": {"near_km": 5}}).encode()).decode().rstrip("=")
        raw = "# paste alert codes here, one per line\n" + code + "\n" + json.dumps({"s": sub}) + "\nnot a code\n"
        devs = check.parse_devices(raw)
        self.assertEqual(len(devs), 2)
        self.assertEqual(devs[0]["prefs"]["near_km"], 5)
        self.assertEqual(devs[0]["prefs"]["name"], "Edmonds")
        self.assertEqual(devs[0]["id"], devs[1]["id"])


class DeadDeviceTests(unittest.TestCase):
    """A phone whose push subscription the push service dropped is recorded in state["dead"]."""

    WHEN = "2026-11-23 22:58:00"

    def device(self, dev_id="aaaaaaaaaaaa"):
        return {"id": dev_id, "sub": {"endpoint": "https://push.example/" + dev_id}, "prefs": dict(PREFS), "roaming": False}

    @staticmethod
    def gone(device, payload, vapid):
        device["gone"] = True
        return False

    @staticmethod
    def flaky(device, payload, vapid):
        device["gone"] = False
        return False

    @staticmethod
    def ok(device, payload, vapid):
        device["gone"] = False
        return True

    def run_once(self, devices, state, sender, when=None):
        when = when or self.WHEN
        check.process(devices, state, upto(when), [], at(when), "key", sender)

    def test_rejected_subscription_is_recorded_and_not_marked_alerted(self):
        state = {}
        self.run_once([self.device()], state, self.gone)
        self.assertEqual(list(state["dead"]), ["aaaaaaaaaaaa"])
        self.assertEqual(state["devices"]["aaaaaaaaaaaa"], {})  # reports stay unalerted, so a re-subscribed phone still hears

    def test_first_rejection_time_is_kept(self):
        state = {}
        self.run_once([self.device()], state, self.gone)
        first = dict(state["dead"])
        check.process([self.device()], state, upto(self.WHEN), [], at(self.WHEN) + 600, "key", self.gone)
        self.assertEqual(state["dead"], first)

    def test_other_push_failure_is_not_recorded(self):
        state = {}
        self.run_once([self.device()], state, self.flaky)
        self.assertNotIn("dead", state)

    def test_successful_push_clears_the_record(self):
        state = {"dead": {"aaaaaaaaaaaa": 1}}
        self.run_once([self.device()], state, self.ok)
        self.assertNotIn("dead", state)

    def test_record_is_dropped_when_the_device_is_removed(self):
        state = {"dead": {"aaaaaaaaaaaa": 1, "bbbbbbbbbbbb": 2}}
        self.run_once([self.device("bbbbbbbbbbbb")], state, self.gone, when="2026-11-27 18:00:00")  # nothing to alert on
        self.assertEqual(list(state["dead"]), ["bbbbbbbbbbbb"])

    def test_no_dead_key_when_all_is_well(self):
        state = {}
        self.run_once([self.device()], state, self.ok)
        self.assertNotIn("dead", state)

    def test_test_notification_flags_dropped_phones(self):
        state = {"devices": {"keep": {"seen": []}}}
        check.send_test([self.device("aaaaaaaaaaaa"), self.device("bbbbbbbbbbbb")], state, 1000, "key",
                        lambda d, p, v: d.update(gone=d["id"] == "aaaaaaaaaaaa") or d["id"] != "aaaaaaaaaaaa")
        self.assertEqual(state["dead"], {"aaaaaaaaaaaa": 1000})
        self.assertEqual(state["devices"], {"keep": {"seen": []}})  # test sends don't touch alert history
        check.send_test([self.device("aaaaaaaaaaaa")], state, 2000, "key", self.ok)
        self.assertNotIn("dead", state)

    def test_send_flags_a_410_as_gone(self):
        import types

        class FakeResponse:
            status_code = 410

        class FakeError(Exception):
            response = FakeResponse()

        def webpush(**kwargs):
            raise FakeError("gone")

        fake = types.ModuleType("pywebpush")
        fake.WebPushException = FakeError
        fake.webpush = webpush
        saved = sys.modules.get("pywebpush")
        sys.modules["pywebpush"] = fake
        try:
            dev = self.device()
            self.assertFalse(check.send(dev, {"title": "t", "body": "b"}, "key"))
            self.assertTrue(dev["gone"])
        finally:
            if saved is None:
                del sys.modules["pywebpush"]
            else:
                sys.modules["pywebpush"] = saved


if __name__ == "__main__":
    unittest.main()
