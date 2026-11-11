"""Shared review resolution works without installed Review/Worker metadata."""

import _isolated_state  # noqa: F401  (first: see tests/_isolated_state.py)

# isort: split
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tauceti_worker import review_runtime
from tauceti_worker.config import NoProgress


class ReviewRuntime(unittest.TestCase):
    def engine(self, root):
        (root / "runner").mkdir(parents=True)
        (root / "runner/cli.py").write_text('print("engine")')
        (root / "rubrics").mkdir()
        return root

    def test_source_override_needs_no_distribution_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.engine(Path(directory) / "engine")
            with (
                patch.dict(os.environ, {"TAUCETI_REVIEW_ENGINE_DIR": str(root), "TAUCETI_REVIEW_REF": ""}),
                patch("importlib.metadata.distribution", side_effect=AssertionError("installed distribution assumed")),
                patch("tauceti_worker.agents.fetch_ref", side_effect=AssertionError("override was ignored")),
            ):
                runtime = review_runtime.resolve(SimpleNamespace(state=Path(directory)))
            command = runtime.command("7", "--post")
            self.assertEqual(command[:2], [sys.executable, str(root / "runner/cli.py")])
            self.assertIn("--repo-dir", command)
            self.assertEqual(command[-2:], ["7", "--post"])

    def test_public_engine_resolution_does_not_inherit_native_git_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            self.engine(state / "refs/review-engine")
            inherited = dict(
                TAUCETI_SOURCE_BINDING="native",
                TAUCETI_FORGEJO_TOKEN_FILE="/private/token",
                GIT_NO_LAZY_FETCH="1",
                GIT_CONFIG_COUNT="1",
                GIT_CONFIG_KEY_0="protocol.allow",
                GIT_CONFIG_VALUE_0="never",
            )

            def fetch(repo, path):
                self.assertNotIn("TAUCETI_SOURCE_BINDING", os.environ)
                self.assertNotIn("TAUCETI_FORGEJO_TOKEN_FILE", os.environ)
                settings = {
                    os.environ.get(f"GIT_CONFIG_KEY_{i}"): os.environ.get(f"GIT_CONFIG_VALUE_{i}")
                    for i in range(int(os.environ.get("GIT_CONFIG_COUNT", "0")))
                }
                self.assertNotEqual(settings.get("protocol.allow"), "never")
                self.assertNotEqual(os.environ.get("GIT_NO_LAZY_FETCH"), "1")
                return True

            with (
                patch.dict(os.environ, {**inherited, "TAUCETI_REVIEW_REF": "", "TAUCETI_REVIEW_ENGINE_DIR": ""}),
                patch("tauceti_worker.agents.fetch_ref", side_effect=fetch),
                patch("subprocess.run", return_value=SimpleNamespace(returncode=1, stdout="")),
            ):
                review_runtime.resolve(SimpleNamespace(state=state))
                self.assertEqual(os.environ["TAUCETI_SOURCE_BINDING"], "native")

    def test_invalid_configured_revision_is_rejected_before_fetch(self):
        with patch.dict(os.environ, {"TAUCETI_REVIEW_REF": "floating-branch"}), self.assertRaises(NoProgress):
            review_runtime.resolve(SimpleNamespace(state=Path("/unused")))

    def test_configured_source_runs_a_fresh_snapshot_of_a_moving_branch(self):
        import subprocess

        def git(*args, cwd):
            subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            upstream = self.engine(root / "TauCetiReview")
            (upstream / "rubrics/correctness.md").write_text("rubric")  # Git does not track empty directories
            git("init", "-q", "-b", "main", cwd=upstream)
            git(
                "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "main", cwd=upstream
            )
            git("checkout", "-q", "-b", "local/fix", cwd=upstream)
            git("add", ".", cwd=upstream)
            git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "fix", cwd=upstream)
            git("checkout", "-q", "main", cwd=upstream)  # the operator's tree is elsewhere; it must not matter
            state = root / "state"
            environment = {
                "TAUCETI_REVIEW_SOURCE": f"git+file://{upstream}@local/fix",
                "TAUCETI_REVIEW_ENGINE_DIR": "",
                "TAUCETI_REVIEW_REF": "",
            }
            with (
                patch.dict(os.environ, environment),
                patch("tauceti_worker.agents.fetch_ref", side_effect=AssertionError("default engine fetched")),
            ):
                first = review_runtime.resolve(SimpleNamespace(state=state))
                self.assertNotEqual(first.directory.resolve(), upstream.resolve())
                self.assertTrue(first.directory.is_relative_to(state))
                self.assertEqual(first.command()[1], str(first.directory / "runner/cli.py"))
                git("checkout", "-q", "local/fix", cwd=upstream)
                (upstream / "runner/cli.py").write_text('print("fixed")')
                git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-am", "more", cwd=upstream)
                second = review_runtime.resolve(SimpleNamespace(state=state))
            head = subprocess.run(["git", "-C", str(upstream), "rev-parse", "HEAD"], capture_output=True, text=True)
            self.assertEqual(second.directory, first.directory)
            self.assertNotEqual(second.revision, first.revision)
            self.assertEqual(second.revision, head.stdout.strip())
            self.assertEqual((second.directory / "runner/cli.py").read_text(), 'print("fixed")')

            with patch.dict(os.environ, {**environment, "TAUCETI_REVIEW_SOURCE": f"git+file://{root}/missing@x"}):
                with self.assertRaises(NoProgress):
                    review_runtime.resolve(SimpleNamespace(state=state))

    def test_source_parsing_keeps_slashed_branches_and_authority_users(self):
        parse = review_runtime.parse_source
        self.assertEqual(
            parse("git+file:///home/me/TauCetiReview@local/claude-oauth-token"),
            ("file:///home/me/TauCetiReview", "local/claude-oauth-token"),
        )
        self.assertEqual(
            parse("git+https://github.com/me/TauCetiReview"), ("https://github.com/me/TauCetiReview", None)
        )
        self.assertEqual(parse("git+ssh://git@github.com/me/Review@main"), ("ssh://git@github.com/me/Review", "main"))
        with self.assertRaises(NoProgress):
            parse("/just/a/path")

    def test_pending_work_recognizes_both_plan_names_and_unchanged_completion(self):
        import json

        with tempfile.TemporaryDirectory() as directory:
            cfg = SimpleNamespace(state=Path(directory))
            for name in ("plan.json", "post_plan.json"):
                work = cfg.state / "review-work" / name
                work.mkdir(parents=True)
                (work / "review-context.json").write_text(json.dumps(dict(pr=7, head="a" * 40)))
                (work / name).write_text(json.dumps(dict(head_sha="a" * 40)))
                self.assertEqual(review_runtime.pending_reviews(cfg), {(7, "a" * 40)})
                (work / "publication.json").write_text("{unreadable")
                self.assertEqual(review_runtime.pending_reviews(cfg), {(7, "a" * 40)})
                (work / "publication.json").unlink()
                (work / name).write_text(json.dumps(dict(head_sha="a" * 40, review_changed=False)))
                self.assertEqual(review_runtime.pending_reviews(cfg), set())

    def test_recovery_processes_good_work_before_deferring_an_unreadable_receipt(self):
        import json

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cfg = SimpleNamespace(state=root, store=root / "ledger.json", store_dir=root)
            worker = SimpleNamespace(cfg=cfg, gh=SimpleNamespace(repo="team/project"))
            bad = root / "review-work/a-unreadable"
            good = bad.with_name("z-good")
            bad.mkdir(parents=True)
            good.mkdir()
            (bad / "publication.json").write_text("{invalid")
            (good / "publication.json").write_text(
                json.dumps(
                    dict(
                        source=dict(forge=dict(kind="github", url="https://github.com"), name="team/project"),
                        ledger=str(cfg.store),
                        state="prepared",
                        pr=7,
                        head="a" * 40,
                    )
                )
            )
            (good / "review-context.json").write_text(json.dumps(dict(lifecycle=2)))
            foreign = bad.with_name("a-foreign")
            foreign.mkdir()
            record = json.loads((good / "publication.json").read_text())
            record["source"]["name"] = "other/repository"
            (foreign / "publication.json").write_text(json.dumps(record))
            runtime = review_runtime.ReviewRuntime(root / "engine", "a" * 40)
            from tauceti_worker import live_use

            with (
                patch.object(review_runtime, "resolve", return_value=runtime),
                patch("subprocess.run", return_value=SimpleNamespace(returncode=86)) as run,
                # Liveness scans every process of the user, which concurrent test modules share; this
                # test is about receipt ordering, so no process holds the workspaces.
                patch.object(live_use, "live_users", return_value=[]),
            ):
                self.assertFalse(review_runtime.recover(worker))
            self.assertIn("z-good", run.call_args.args[0])
            self.assertNotIn("a-unreadable", run.call_args.args[0])
            self.assertNotIn("a-foreign", run.call_args.args[0])
            self.assertEqual((bad / "publication.json").read_text(), "{invalid")


if __name__ == "__main__":
    unittest.main()
