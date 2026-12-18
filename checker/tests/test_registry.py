"""Tests for reading phones from the Cloudflare Worker registry. Run: python -m unittest discover checker/tests"""

import io
import json
import os
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import check  # noqa: E402

HERE = os.path.dirname(__file__)
with open(os.path.join(HERE, "sample_sightings.json"), encoding="utf-8") as f:
    SAMPLE = json.load(f)


def rec(endpoint="https://fcm.googleapis.com/fcm/send/one", dead_at=None, **prefs):
    out = {"s": {"endpoint": endpoint, "keys": {"p256dh": "p", "auth": "a"}}, "p": prefs, "roam": None, "dead_at": dead_at}
    out["id"] = check.device_from(out)["id"]
    return out


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def reply(obj):
    return FakeResponse(json.dumps(obj).encode())


class FetchRegistryTests(unittest.TestCase):
    def test_reads_devices_sends_the_token_and_flags_dead_ones(self):
        seen = {}

        def urlopen(req, timeout=None):
            seen["auth"] = req.get_header("Authorization")
            seen["url"] = req.full_url
            return reply({"devices": [rec("https://fcm.googleapis.com/fcm/send/a", near_km=5), rec("https://fcm.googleapis.com/fcm/send/b", dead_at=1234)]})

        with mock.patch("urllib.request.urlopen", urlopen):
            devices = check.fetch_registry("https://w.example/", "tok-123")
        self.assertEqual(seen, {"auth": "Bearer tok-123", "url": "https://w.example/api/devices"})
        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0]["prefs"]["near_km"], 5)
        self.assertNotIn("registry_dead", devices[0])
        self.assertEqual(devices[1]["registry_dead"], 1234)

    def test_skips_records_without_a_subscription(self):
        with mock.patch("urllib.request.urlopen", lambda req, timeout=None: reply({"devices": [{"p": {}}, "junk", rec()]})):
            self.assertEqual(len(check.fetch_registry("https://w.example", "t")), 1)

    def test_retries_then_gives_up_instead_of_returning_an_empty_list(self):
        calls = []

        def urlopen(req, timeout=None):
            calls.append(1)
            raise urllib.error.URLError("boom")

        with mock.patch("urllib.request.urlopen", urlopen):
            with self.assertRaises(check.RegistryError):
                check.fetch_registry("https://w.example", "t", sleep=lambda s: None)
        self.assertEqual(len(calls), 3)

    def test_recovers_from_one_failure(self):
        results = [urllib.error.URLError("blip"), reply({"devices": [rec()]})]

        def urlopen(req, timeout=None):
            r = results.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        with mock.patch("urllib.request.urlopen", urlopen):
            self.assertEqual(len(check.fetch_registry("https://w.example", "t", sleep=lambda s: None)), 1)

    def test_wrong_token_is_not_retried(self):
        calls = []

        def urlopen(req, timeout=None):
            calls.append(1)
            raise urllib.error.HTTPError(req.full_url, 401, "no", {}, None)

        with mock.patch("urllib.request.urlopen", urlopen):
            with self.assertRaises(check.RegistryError):
                check.fetch_registry("https://w.example", "bad", sleep=lambda s: None)
        self.assertEqual(len(calls), 1)

    def test_odd_response_shape_is_an_error(self):
        with mock.patch("urllib.request.urlopen", lambda req, timeout=None: reply([1, 2])):
            with self.assertRaises(check.RegistryError):
                check.fetch_registry("https://w.example", "t", sleep=lambda s: None)


class DeadReportingTests(unittest.TestCase):
    def test_registry_dead_devices_are_skipped_and_kept_in_state(self):
        d = check.device_from(rec(dead_at=500))
        d["registry_dead"] = 500
        sent = []
        state = {}
        check.process([d], state, SAMPLE, [], 1.0, "key", lambda *a: sent.append(a) or True)
        self.assertEqual(sent, [])
        self.assertEqual(state["dead"], {d["id"]: 500})

    def test_newly_dead_lists_only_unreported_registry_devices(self):
        a = check.device_from(rec("https://fcm.googleapis.com/fcm/send/a"))
        b = check.device_from(rec("https://fcm.googleapis.com/fcm/send/b", dead_at=5))
        b["registry_dead"] = 5
        c = check.device_from(rec("https://fcm.googleapis.com/fcm/send/c"))
        state = {"dead": {a["id"]: 1, b["id"]: 5, "legacyvar0000": 2}}
        self.assertEqual(check.newly_dead(state, [a, b, c]), [a["id"]])

    def test_report_posts_ids_and_survives_a_failure(self):
        seen = {}

        def urlopen(req, timeout=None):
            seen["body"] = json.loads(req.data)
            seen["auth"] = req.get_header("Authorization")
            seen["method"] = req.get_method()
            return reply({"marked": 1})

        with mock.patch("urllib.request.urlopen", urlopen):
            check.report_dead("https://w.example", "tok", ["abc"])
        self.assertEqual(seen, {"body": {"ids": ["abc"]}, "auth": "Bearer tok", "method": "POST"})

        def boom(req, timeout=None):
            raise urllib.error.URLError("down")

        with mock.patch("urllib.request.urlopen", boom):
            check.report_dead("https://w.example", "tok", ["abc"])  # prints a warning, doesn't raise
        with mock.patch("urllib.request.urlopen", boom):
            check.report_dead("https://w.example", "tok", [])  # nothing to say, nothing sent


class MainWithRegistryTests(unittest.TestCase):
    def run_main(self, env, urlopen, state=None, sender=None):
        import tempfile

        path = os.path.join(tempfile.mkdtemp(), "state.json")
        if state is not None:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(state, f)
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("sys.argv", ["check.py", path]), \
                mock.patch("urllib.request.urlopen", urlopen), mock.patch.object(check, "fetch_sightings", return_value=[]), \
                mock.patch.object(check, "fetch_detections", return_value=[]), mock.patch.object(check, "send", sender or (lambda *a: True)):
            check.main()
        return path

    def test_a_dead_registry_does_not_wipe_alert_history(self):
        state = {"devices": {"aaaaaaaaaaaa": {"seen": ["x"]}}}

        def urlopen(req, timeout=None):
            raise urllib.error.URLError("down")

        with mock.patch("time.sleep", lambda s: None):
            with self.assertRaises(SystemExit) as cm:
                self.run_main({"REGISTRY_URL": "https://w.example", "REGISTRY_TOKEN": "t", "VAPID_PRIVATE": "k"}, urlopen, state)
        self.assertIn("registry", str(cm.exception))

    def test_missing_token_is_a_clear_error(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_main({"REGISTRY_URL": "https://w.example", "VAPID_PRIVATE": "k"}, lambda req, timeout=None: reply({}))
        self.assertIn("REGISTRY_TOKEN", str(cm.exception))

    def test_registry_phones_are_checked_and_rejected_ones_reported(self):
        good = rec("https://fcm.googleapis.com/fcm/send/good")
        bad = rec("https://fcm.googleapis.com/fcm/send/bad")
        posts = []

        def urlopen(req, timeout=None):
            if req.full_url.endswith("/api/devices"):
                return reply({"devices": [good, bad]})
            posts.append(json.loads(req.data))
            return reply({"marked": 1})

        def sender(device, payload, vapid):
            device["gone"] = device["id"] == bad["id"]
            return not device["gone"]

        with mock.patch.object(check, "decide", lambda s, p, ds, now, det: {"title": "t", "body": "b"}):
            path = self.run_main({"REGISTRY_URL": "https://w.example", "REGISTRY_TOKEN": "t", "VAPID_PRIVATE": "k"}, urlopen, sender=sender)
        self.assertEqual(posts, [{"ids": [bad["id"]]}])
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(list(saved["dead"]), [bad["id"]])


if __name__ == "__main__":
    unittest.main()
