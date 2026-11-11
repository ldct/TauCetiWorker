#!/usr/bin/env python3
"""Shared notification thread cache: strictly offline, including concurrent processes.

Review workers that share one GitHub credential share the PR -> notification-thread mapping
found by one bounded scan, and a one-minute per-repository scan throttle. Mute outcomes are
never cached: every posted review can re-subscribe the account, so each review still PUTs.
"""

import _isolated_state  # noqa: F401  (first: see tests/_isolated_state.py)

# isort: split
import hashlib
import json
import multiprocessing
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tauceti_worker import github
from tauceti_worker import github_notifications as notifications
from tauceti_worker import github_transport as transport

REPO = "TauCetiProject/TauCeti"


def cp(stdout="", rc=0, stderr=""):
    return subprocess.CompletedProcess(["fake-gh"], rc, stdout, stderr)


def thread(pr=42, id="123", repo=REPO, kind="PullRequest"):
    return {"id": id, "subject": {"type": kind, "url": f"https://api.github.com/repos/{repo}/pulls/{pr}"}}


def concurrent_review(start, results, calls, missing):
    def lookup(*args):
        with open(calls, "a") as stream:
            stream.write("lookup\n")
        time.sleep(0.1)
        return cp(json.dumps([] if missing else [thread(42), thread(43, "124")]))

    def write(*args, **kwargs):
        with open(calls, "a") as stream:
            stream.write("write\n")
        return cp('{"ignored":true}')

    start.wait(10)
    with (
        patch.object(github.GitHub, "_gh", side_effect=lookup),
        patch.object(github, "run", side_effect=write),
        patch.object(notifications.subprocess, "run", side_effect=AssertionError("unexpected subprocess")),
        patch.object(github, "log"),
    ):
        results.put(github.GitHub(REPO).ignore_pr_notifications(42))


class NotificationCacheTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        env = patch.dict(
            os.environ,
            {
                "HOME": str(self.root),
                "GH_TOKEN": "personal-secret-A",
                "TAUCETI_GITHUB_SHARED_DIR": str(self.root / "s"),
            },
            clear=True,
        )
        env.start()
        self.addCleanup(env.stop)
        self.stored = patch.object(
            notifications.subprocess, "run", side_effect=AssertionError("unexpected subprocess")
        ).start()
        patch.object(github, "log").start()
        self.lookup = patch.object(github.GitHub, "_gh", return_value=cp(json.dumps([thread()]))).start()
        self.write = patch.object(github, "run", return_value=cp('{"ignored":true}')).start()
        self.addCleanup(patch.stopall)

    def path(self, repo=REPO):
        digest = hashlib.sha256(repo.lower().encode()).hexdigest()
        return transport.root() / "notifications" / transport.scope() / (digest + ".json")

    def mute(self, pr=42, repo=REPO):
        # Deliberately create new instances: persistence must not depend on one
        # worker instance, an in-memory LRU, or a single round.
        return github.GitHub(repo).ignore_pr_notifications(pr)

    def save(self, record):
        self.path().write_text(json.dumps(record))

    def test_shared_success_never_suppresses_later_write(self):
        self.assertTrue(self.mute())
        self.assertTrue(self.mute())
        self.assertEqual(self.lookup.call_count, 1)
        self.assertEqual(self.write.call_count, 2)
        self.assertEqual(stat.S_IMODE(self.path().parent.stat().st_mode), 0o700)
        for path in self.path().parent.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertNotIn("personal-secret-A", path.read_text())
        self.assertNotIn("personal-secret-A", str(self.path()))
        record = json.loads(self.path().read_text())
        self.assertEqual(set(record), {"version", "threads", "refreshed"})
        self.assertNotIn("ignored", self.path().read_text())

    def test_all_valid_prs_on_all_fetched_pages_are_cached(self):
        page1 = [thread(1, "101"), thread(2, "102")] + [None] * 98
        page2 = [thread(42), thread(43, "143"), thread(44, "144"), thread(45, "bad")]
        self.lookup.side_effect = [cp(json.dumps(page1)), cp(json.dumps(page2))]
        self.assertTrue(self.mute())
        for pr in (1, 2, 43, 44):
            self.assertTrue(self.mute(pr))
        self.assertFalse(self.mute(45))
        self.assertEqual(self.lookup.call_count, 2)
        self.assertEqual(self.write.call_count, 5)
        self.assertEqual(len(json.loads(self.path().read_text())["threads"]), 5)

    def test_repository_isolation_and_case_normalization(self):
        self.assertTrue(self.mute())
        self.assertTrue(self.mute(repo=REPO.lower()))
        self.assertFalse(self.mute(repo="other/repo"))
        self.assertEqual(self.lookup.call_count, 2)
        self.assertEqual(self.write.call_count, 2)

    def test_credentials_and_hosts_are_isolated(self):
        self.assertTrue(self.mute())
        os.environ["GH_TOKEN"] = "personal-secret-B"
        self.lookup.return_value = cp(json.dumps([thread(id="456")]))
        self.assertTrue(self.mute())
        self.assertIn("/456/", self.write.call_args.args[0][4])
        os.environ["GH_TOKEN"] = "personal-secret-A"
        self.assertTrue(self.mute())
        self.assertIn("/123/", self.write.call_args.args[0][4])
        self.assertEqual(self.lookup.call_count, 2)
        with patch.dict(os.environ, {"GH_HOST": "enterprise.example"}):
            self.assertTrue(self.mute())
            self.assertIn("/456/", self.write.call_args.args[0][4])
        self.assertEqual(self.lookup.call_count, 3)
        self.assertEqual(len(list((transport.root() / "notifications").iterdir())), 3)

    def test_stored_gh_login_is_fingerprinted_without_persisting_it(self):
        os.environ.pop("GH_TOKEN")
        self.stored.side_effect = None
        self.stored.return_value = cp("stored-secret\n")
        self.assertTrue(self.mute())
        self.assertTrue(self.mute())
        self.assertEqual(self.lookup.call_count, 1)
        self.assertEqual(self.stored.call_args.args[0][1:], ["auth", "token", "--hostname", "github.com"])
        expected = transport.scope({"GH_TOKEN": "stored-secret", "GH_HOST": "github.com"})
        self.assertTrue((transport.root() / "notifications" / expected).is_dir())
        # No stored credential: still a bounded, unshared operation.
        self.stored.return_value = cp(rc=1)
        self.assertTrue(self.mute())
        self.assertEqual(self.lookup.call_count, 2)

    def test_thread_ttl_is_not_extended_by_hits(self):
        with patch.object(notifications.time, "time", return_value=1000):
            self.assertTrue(self.mute())
        with patch.object(notifications.time, "time", return_value=1000 + notifications.THREAD_TTL - 1):
            self.assertTrue(self.mute())
            self.assertEqual(self.lookup.call_count, 1)
        with patch.object(notifications.time, "time", return_value=1000 + notifications.THREAD_TTL):
            self.assertTrue(self.mute())
            self.assertEqual(self.lookup.call_count, 2)
        self.assertEqual(self.write.call_count, 3)

    def test_shared_negative_refresh_ttl_across_different_prs(self):
        self.lookup.return_value = cp("[]")
        with patch.object(notifications.time, "time", return_value=1000):
            self.assertFalse(self.mute(42))
        self.lookup.return_value = cp(json.dumps([thread(43)]))
        with patch.object(notifications.time, "time", return_value=1059):
            self.assertFalse(self.mute(43))
            self.assertEqual(self.lookup.call_count, 1)
        with patch.object(notifications.time, "time", return_value=1060):
            self.assertTrue(self.mute(43))
            self.assertEqual(self.lookup.call_count, 2)
        self.assertEqual(self.write.call_count, 1)

    def test_successful_scan_also_throttles_missing_prs(self):
        self.assertTrue(self.mute())
        self.assertFalse(self.mute(99))
        self.assertEqual(self.lookup.call_count, 1)
        self.assertEqual(self.write.call_count, 1)

    def test_bounded_missing_lookup(self):
        self.lookup.return_value = cp(json.dumps([thread(1)] * 100))
        self.assertFalse(self.mute(42))
        self.assertFalse(self.mute(43))
        self.assertEqual(self.lookup.call_count, 3)
        self.write.assert_not_called()

    def test_failed_scan_keeps_prior_page_mappings_and_short_backoff(self):
        self.lookup.side_effect = [cp(json.dumps([thread(1)] * 100)), cp(rc=1, stderr="HTTP 403")]
        self.assertFalse(self.mute())
        self.assertFalse(self.mute(43))
        self.assertTrue(self.mute(1))
        self.assertEqual(self.lookup.call_count, 2)
        self.assertEqual(self.write.call_count, 1)

    def test_404_evicts_only_target_without_immediate_scan_or_retry(self):
        self.lookup.return_value = cp(json.dumps([thread(), thread(43, "124")]))
        self.assertTrue(self.mute())
        self.write.return_value = cp(rc=1, stderr="gh: Not Found (HTTP 404)")
        self.assertFalse(self.mute())
        self.assertEqual(self.lookup.call_count, 1)
        self.assertEqual(self.write.call_count, 2)
        record = json.loads(self.path().read_text())
        self.assertEqual(list(record["threads"]), ["43"])
        self.assertIsNone(record["refreshed"])
        self.lookup.return_value = cp(json.dumps([thread(id="456")]))
        self.write.return_value = cp('{"ignored":true}')
        self.assertTrue(self.mute())
        self.assertIn("/456/", self.write.call_args.args[0][4])
        self.assertTrue(self.mute(43))
        self.assertIn("/124/", self.write.call_args.args[0][4])
        self.assertEqual(self.lookup.call_count, 2)
        self.assertEqual(self.write.call_count, 4)

    def test_cached_writes_require_strict_confirmation_and_never_retry(self):
        self.assertTrue(self.mute())
        responses = [
            cp(""),
            cp("invalid"),
            cp("null"),
            cp("[]"),
            cp("{}"),
            cp('{"ignored":false}'),
            cp('{"ignored":"true"}'),
            cp('{"ignored":1}'),
            cp(rc=1, stderr="HTTP 403 secondary rate limit"),
            cp(rc=1, stderr="HTTP 429"),
            cp(rc=1, stderr="HTTP 504"),
            OSError("write failed"),
        ]
        for response in responses:
            with self.subTest(response=response):
                self.write.side_effect = [response]
                self.assertFalse(self.mute())
        self.assertEqual(self.lookup.call_count, 1)
        self.assertEqual(self.write.call_count, 1 + len(responses))

    def test_cache_entries_bounded_and_expired_entries_pruned(self):
        with patch.object(notifications.time, "time", return_value=1000):
            with notifications.notification_threads(REPO) as cache:
                for pr in range(2010):
                    cache.remember(pr, str(pr + 1))
        record = json.loads(self.path().read_text())
        self.assertEqual(len(record["threads"]), notifications.MAX_ENTRIES)
        self.assertNotIn("0", record["threads"])  # the oldest are dropped first
        with patch.object(notifications.time, "time", return_value=1000 + notifications.THREAD_TTL):
            with notifications.notification_threads(REPO) as cache:
                self.assertEqual(cache.threads, {})
                cache.remember(42, "123")
        self.assertEqual(len(json.loads(self.path().read_text())["threads"]), 1)

    def test_corrupt_cache_recovers_and_future_timestamps_are_rejected(self):
        self.assertTrue(self.mute())
        for data in ("invalid", "[]", "null", '{"version":1}', "[" * 2000, "x" * (notifications._MAX_BYTES + 1)):
            with self.subTest(data=data[:20]):
                self.path().write_text(data)
                before = self.lookup.call_count
                self.assertTrue(self.mute())
                self.assertEqual(self.lookup.call_count, before + 1)
        self.path().write_bytes(b"\xff\xfe")
        before = self.lookup.call_count
        self.assertTrue(self.mute())
        self.assertEqual(self.lookup.call_count, before + 1)
        record = json.loads(self.path().read_text())
        for saved in (time.time() + 10000, float("nan"), float("inf"), True, "123", 10**1000):
            record["threads"]["42"]["saved_at"] = saved
            record["refreshed"] = saved
            self.path().write_text(json.dumps(record))
            before = self.lookup.call_count
            self.assertTrue(self.mute())
            self.assertEqual(self.lookup.call_count, before + 1)
            record = json.loads(self.path().read_text())

    def test_invalid_cached_ids_never_used(self):
        self.assertTrue(self.mute())
        record = json.loads(self.path().read_text())
        for id in ("../bad", "", True, None, "١٢٣", "1" * 31):
            record["threads"]["42"]["id"] = id
            record["refreshed"] = None
            self.save(record)
            before = self.lookup.call_count
            self.assertTrue(self.mute())
            self.assertEqual(self.lookup.call_count, before + 1)
        record["version"] = 2
        self.save(record)
        before = self.lookup.call_count
        self.assertTrue(self.mute())
        self.assertEqual(self.lookup.call_count, before + 1)

    def test_bypass_and_unavailable_storage_fall_back_without_repeating_operations(self):
        with patch.dict(os.environ, {"TAUCETI_GITHUB_CACHE_BYPASS": "1"}):
            self.assertTrue(self.mute())
            self.assertTrue(self.mute())
        self.assertFalse(self.path().exists())
        for target in ((transport, "locked"), (transport, "atomic")):
            with patch.object(*target, side_effect=OSError("unavailable")):
                self.assertTrue(self.mute())
                self.assertTrue(self.mute())
        self.assertEqual(self.lookup.call_count, 6)
        self.assertEqual(self.write.call_count, 6)
        self.assertFalse(self.path().exists())

    def test_credential_rotation_during_lookup_is_not_persisted(self):
        def rotate(*args):
            os.environ["GH_TOKEN"] = "personal-secret-B"
            return cp(json.dumps([thread()]))

        old = self.path()
        self.lookup.side_effect = rotate
        self.assertTrue(self.mute())
        self.assertFalse(old.exists())
        self.assertEqual(self.lookup.call_count, 1)
        self.assertEqual(self.write.call_count, 1)

    def test_multiprocess_cold_and_negative_cache_prevent_stampedes(self):
        context = multiprocessing.get_context("fork")
        for missing in (False, True):
            with self.subTest(missing=missing):
                os.environ["GH_TOKEN"] = f"concurrent-token-{missing}"
                calls = self.root / f"calls-{missing}"
                start, results = context.Event(), context.Queue()
                processes = [
                    context.Process(target=concurrent_review, args=(start, results, calls, missing)) for _ in range(4)
                ]
                for process in processes:
                    process.start()
                start.set()
                try:
                    self.assertEqual([results.get(timeout=10) for _ in processes], [not missing] * 4)
                    for process in processes:
                        process.join(10)
                        self.assertEqual(process.exitcode, 0)
                    operations = calls.read_text().splitlines()
                    self.assertEqual(operations.count("lookup"), 1)
                    self.assertEqual(operations.count("write"), 0 if missing else 4)
                finally:
                    for process in processes:
                        if process.is_alive():
                            process.terminate()
                        process.join(10)
                    results.close()


if __name__ == "__main__":
    unittest.main()
