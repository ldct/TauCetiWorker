"""Disproved compact projections cause fresh history reads, never negative suppression."""

import _isolated_state  # noqa: F401  (first: see tests/_isolated_state.py)

# isort: split
import copy
import importlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tauceti_worker.constants import SBCACHE_BACKSTOP_S
from tauceti_worker.review_state import ReviewState
from tauceti_worker.survey_facts import CONTRACT, summarize
from tauceti_worker.work_units import _still_actionable_direct

survey = importlib.import_module("tauceti_worker.survey")
HEAD, OLD, NEW = "a" * 40, "b" * 40, "c" * 40


def comments(head):
    return [
        {
            "id": 1,
            "updated_at": "2026-11-17T01:00:00Z",
            "body": "<!--tauceti-scoreboard--> <!--tauceti-meta:v1 "
            + json.dumps({"head_sha": head, "states": {"reuse": "green"}, "replies_through": 0})
            + "-->",
        }
    ]


class MismatchedSurvey(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.dict(
                os.environ,
                {"TAUCETI_GITHUB_STATE_URL": "https://state.test", "TAUCETI_ROADMAP_ONLY": "any"},
            )
        )
        self.cfg = SimpleNamespace(
            wid="test", state=Path(tmp), sbcache=Path(tmp) / "sb", store_dir=Path(tmp) / "review"
        )
        self.row = {
            "contract": CONTRACT,
            "pr": {
                "number": 42,
                "author": {"login": "author"},
                "headRefOid": HEAD,
                "headRefName": "roadmap/work",
                "headRepositoryOwner": {"login": "author"},
                "labels": [],
                "statusCheckRollup": [{"context": "build", "state": "SUCCESS"}],
            },
            "review": {**summarize(comments(OLD), []), "issue_complete": True, "review_complete": True},
        }
        self.gh = SimpleNamespace(
            repo="org/repo",
            issue_comments=Mock(return_value=comments(HEAD)),
            review_comments=Mock(return_value=[]),
            pr_view=Mock(side_effect=AssertionError("completed heads need no direct read")),
        )
        self.counters = SimpleNamespace(read=lambda _: 0)

    def select(self, row=None):
        rs = ReviewState(self.cfg, self.gh)
        with (
            patch("tauceti_worker.github_state.read_survey", return_value=(True, [row or self.row])),
            patch.object(survey, "me", return_value="reviewer"),
        ):
            sv = survey.survey(self.cfg, self.gh, rs, self.counters, stages=["review"], cached_only=True)
        return rs, sv.reviewable.actionable

    def learn(self):
        rs, candidates = self.select()
        self.assertEqual([c.pr for c in candidates], [42])
        w = SimpleNamespace(rs=rs, gh=self.gh)
        self.assertIs(_still_actionable_direct("review", w, None, candidates[0]), False)
        self.assertTrue(rs._survey_mismatch_path(42).exists())
        return rs

    def test_next_process_reads_histories_instead_of_reoffering_completed_head(self):
        self.learn()
        for _ in range(3):
            self.gh.issue_comments.reset_mock()
            self.gh.review_comments.reset_mock()
            rs, candidates = self.select()
            self.assertEqual(candidates, [])
            self.assertNotIn(42, rs._survey_facts)
            self.gh.issue_comments.assert_called_once_with(42)
            self.gh.review_comments.assert_called_once_with(42)
        self.gh.pr_view.assert_not_called()

    def test_new_head_is_not_suppressed(self):
        self.learn()
        row = copy.deepcopy(self.row)
        row["pr"]["headRefOid"] = NEW
        _, candidates = self.select(row)
        self.assertEqual([(c.pr, c.head) for c in candidates], [(42, NEW)])

    def test_new_contest_visible_even_when_projection_does_not_change(self):
        self.learn()
        self.gh.review_comments.return_value = [
            {"id": 5, "body": "<!--tauceti-rubric:reuse-->"},
            {"id": 9, "in_reply_to_id": 5, "body": "Please reconsider", "created_at": "2026-11-17T02:00:00Z"},
        ]
        _, candidates = self.select()
        self.assertEqual([(c.pr, c.contest_reply_id) for c in candidates], [(42, 9)])

    def test_same_instance_reseed_clears_previous_pass_comment_memo(self):
        rs = self.learn()
        self.gh.issue_comments.return_value = []
        self.gh.issue_comments.reset_mock()
        rs.seed_survey([self.row])
        self.assertEqual(rs.gh_meta(42).provenance, "missing")
        self.gh.issue_comments.assert_called_once_with(42)

    def test_deleted_scoreboard_is_not_suppressed(self):
        self.learn()
        self.gh.issue_comments.return_value = []
        _, candidates = self.select()
        self.assertEqual([c.pr for c in candidates], [42])

    def test_corrected_projection_restores_compact_reads(self):
        self.learn()
        row = copy.deepcopy(self.row)
        row["review"]["meta"] = summarize(comments(HEAD), [])["meta"]
        self.gh.issue_comments.reset_mock()
        self.gh.review_comments.reset_mock()
        rs, candidates = self.select(row)
        self.assertEqual(candidates, [])
        self.assertIn(42, rs._survey_facts)
        self.gh.issue_comments.assert_not_called()
        self.gh.review_comments.assert_not_called()

    def test_changed_contest_projection_is_not_discarded(self):
        self.learn()
        row = copy.deepcopy(self.row)
        row["review"]["contest"] = {"id": 11, "rubric": "reuse", "created_at": "now"}
        rs = ReviewState(self.cfg, self.gh)
        rs.seed_survey([row])
        self.assertEqual(rs.newest_contest_reply(42)["id"], 11)
        self.gh.review_comments.assert_not_called()

    def test_fetch_failure_does_not_disprove_projection(self):
        self.gh.issue_comments.return_value = None
        rs = ReviewState(self.cfg, self.gh)
        rs.seed_survey([self.row])
        self.assertEqual(rs.gh_meta(42, force=True).provenance, "fetch_failed")
        self.assertFalse(rs._survey_mismatch_path(42).exists())

    def test_failed_reread_does_not_authorize_review_from_old_disk_evidence(self):
        self.learn()
        self.gh.issue_comments.return_value = None
        _, candidates = self.select()
        self.assertEqual(candidates, [])

    def test_successful_absence_disproves_present_projection(self):
        self.gh.issue_comments.return_value = []
        rs = ReviewState(self.cfg, self.gh)
        rs.seed_survey([self.row])
        self.assertEqual(rs.gh_meta(42, force=True).provenance, "missing")
        self.assertTrue(rs._survey_mismatch_path(42).exists())

    def test_seed_is_snapshotted_before_external_mutation(self):
        rs = ReviewState(self.cfg, self.gh)
        rs.seed_survey([self.row])
        original = copy.deepcopy(self.row)
        self.row["review"]["meta"]["head_sha"] = HEAD
        rs.gh_meta(42, force=True)
        next_rs = ReviewState(self.cfg, self.gh)
        next_rs.seed_survey([original])
        self.assertNotIn(42, next_rs._survey_facts)

    def test_compact_comparison_ignores_noncompact_fields(self):
        row = copy.deepcopy(self.row)
        row["review"]["meta"] = summarize(comments(HEAD), [])["meta"]
        self.gh.issue_comments.return_value[0]["body"] = self.gh.issue_comments.return_value[0]["body"].replace(
            '"head_sha"', '"private_extra_field": "not in compact contract", "head_sha"'
        )
        rs = ReviewState(self.cfg, self.gh)
        rs.seed_survey([row])
        rs.gh_meta(42, force=True)
        self.assertFalse(rs._survey_mismatch_path(42).exists())

    def test_hint_expiry_corruption_and_clock_skew_restore_normal_reads(self):
        rs = self.learn()
        path = rs._survey_mismatch_path(42)
        hint = json.loads(path.read_text())
        for fetched in (
            time.time() - SBCACHE_BACKSTOP_S - 1,
            time.time() + 3600,
            "invalid",
            float("nan"),
            float("inf"),
        ):
            path.write_text(json.dumps({**hint, "fetched_at": fetched}))
            next_rs = ReviewState(self.cfg, self.gh)
            next_rs.seed_survey([self.row])
            self.assertIn(42, next_rs._survey_facts)
        path.write_text("not json")
        self.assertEqual(len(self.select()[1]), 1)

    def test_disabled_service_ignores_hint_and_default_url_has_distinct_binding(self):
        self.learn()
        with patch.dict(os.environ, {"TAUCETI_GITHUB_STATE_URL": ""}):
            self.assertEqual(len(self.select()[1]), 1)
        with patch.dict(os.environ, {"TAUCETI_REPO": "TauCetiProject/TauCeti"}):
            os.environ.pop("TAUCETI_GITHUB_STATE_URL")
            self.assertEqual(len(self.select()[1]), 1)
            self.learn()
            self.assertEqual(self.select()[1], [])

    def test_repository_and_service_binding_and_bust(self):
        rs = self.learn()
        self.gh.repo = "other/repo"
        self.assertEqual(len(self.select()[1]), 1)
        self.gh.repo = "org/repo"
        with patch.dict(os.environ, {"TAUCETI_GITHUB_STATE_URL": "https://other.test"}):
            self.assertEqual(len(self.select()[1]), 1)
        with patch("tauceti_worker.review_state.invalidate"):
            rs.bust(42)
        self.assertFalse(rs._survey_mismatch_path(42).exists())
        self.assertEqual(len(self.select()[1]), 1)

    def test_direct_source_keeps_its_own_cache_boundary(self):
        self.learn()
        self.gh.direct_source = True
        self.gh.cache_namespace = "d" * 64
        rs = ReviewState(self.cfg, self.gh)
        rs.seed_survey([self.row])
        self.assertEqual(rs._survey_facts, {})
        self.assertFalse(rs._survey_mismatch(42, self.row["review"]))


if __name__ == "__main__":
    unittest.main()
