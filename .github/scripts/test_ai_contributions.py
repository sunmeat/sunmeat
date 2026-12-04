import unittest
from datetime import datetime, timezone
from unittest.mock import patch
import ai_contributions as a


class ContributionTests(unittest.TestCase):
    def test_current_and_legacy_identities(self):
        for login, expected in [("cursoragent", "cursor"), ("cursor[bot]", "cursor"),
                                ("Copilot", "copilot"), ("copilot-swe-agent[bot]", "copilot"),
                                ("grok-build[bot]", "cursor"),
                                ("grokbuildagent", "cursor"),
                                ("gemini-code-assist[bot]", "google"),
                                ("chatgpt-codex-connector[bot]", "codex")]:
            self.assertEqual(a.identity(login), {expected})
        self.assertEqual(a.identity(name="Cursor", email="199161495+cursoragent@users.noreply.github.com"), {"cursor"})
        self.assertEqual(a.marker_text("Co-authored-by: Claude Sonnet <noreply@anthropic.com>"), {"claude"})
        self.assertEqual(a.marker_text("Made-with: Google Antigravity"), {"google"})
        self.assertEqual(a.marker_text("AI-Tool: Grok Build"), {"cursor"})
        self.assertEqual(a.identity("google-labs-jules[bot]"), set())
        self.assertEqual(a.pr_agents({"head": {"ref": "jules/fix"}}), set())
        self.assertEqual(a.pr_agents({"head": {"ref": "grok-build/fix"}}), {"cursor"})
        self.assertEqual(a.marker_text("Compare Cursor and Gemini"), set())
        self.assertEqual(a.pr_agents({"head": {"ref": "feature/codex-documentation"}}), set())

    def test_codex_direct_commit_without_trailers_or_pr(self):
        commit = {"sha": "cc8bc7418c4d7b02d919104fbfe4f87819493d4c",
                  "author": {"login": "codex"}, "committer": {"login": "codex"},
                  "commit": {"author": {"name": "Codex", "date": "2026-11-30T14:22:12Z"},
                             "committer": {"name": "Codex"}, "message": "Add UML exports"}}
        entry = {"commits": {}, "prs": {}}
        a.touch_commit(entry, commit, default=True)
        stats, totals = a.summarize({"repos": {"1": entry}}, {"1"})
        self.assertEqual(stats["codex"]["commits"], 1)
        self.assertEqual(totals["marked"], 1)

    def test_copilot_evidence_is_counted(self):
        entry = {"commits": {}, "prs": {}}
        a.touch_commit(entry, {"sha": "x", "commit": {
            "author": {"date": "2026-11-30T00:00:00Z"},
            "message": "Fix navigation\n\nCo-authored-by: Copilot <copilot@github.com>",
        }}, default=True)
        entry["checked"] = "2026-12-01T00:00:00Z"
        state = {"repos": {"1": entry}}
        stats, totals = a.summarize(state, {"1"})
        self.assertEqual(stats["copilot"]["commits"], 1)
        self.assertEqual(totals["marked"], 1)
        self.assertEqual(totals["unmarked"], 0)

        report = a.render(state, {"1"}, datetime(2026, 12, 1, tzinfo=timezone.utc), 0)
        self.assertIn("GitHub Copilot | **1** / 1 |", report)
        self.assertLess(report.index("GitHub Copilot"), report.index("Google Antigravity"))
        self.assertLess(report.index("Google Antigravity"), report.index("Grok Build"))

    def test_explicit_session_and_copilot_app(self):
        self.assertEqual(a.marker_text("Claude-Session: https://claude.ai/code/session_example"), {"claude"})
        self.assertEqual(a.marker_text("Codex-Session: https://chatgpt.com/codex/tasks/example"), {"codex"})
        self.assertEqual(a.marker_text("See https://claude.ai/code/session_example in documentation"), set())
        self.assertEqual(a.identity(name="Copilot App"), {"copilot"})

    def test_incomplete_scan_displays_zero_with_provisional_note(self):
        state = {"repos": {"1": {"commits": {}, "prs": {}}}}
        report = a.render(state, {"1"}, datetime(2026, 12, 1, tzinfo=timezone.utc), 0)
        self.assertIn("**0** / 0", report)
        self.assertIn("History scan in progress (0/1 repositories). Counts are provisional.", report)
        self.assertIn("**Last updated:** 01 Dec 2026, 02:00 (Kyiv)", report)

    def test_dedup_and_week_boundaries(self):
        entry = {"commits": {}, "prs": {}}
        commit = {"sha": "abc", "commit": {"author": {"date": "2026-12-01T00:00:00Z"},
                  "message": "fix\n\nCo-authored-by: Cursor <cursoragent@cursor.com>"}}
        a.touch_commit(entry, commit)
        a.touch_commit(entry, commit, default=True)
        entry["prs"]["1"] = {"created": "2026-11-01T00:00:00Z", "merged": "2026-12-01T00:00:00Z",
                              "agents": ["cursor"], "limited": False}
        stats, totals = a.summarize({"repos": {"1": entry}}, {"1"}, datetime(2026, 11, 30, tzinfo=timezone.utc))
        self.assertEqual(stats["cursor"], {"commits": 1, "opened": 0, "merged": 1, "repos": 1})
        self.assertEqual(totals["default"], 1)

    def test_unchanged_repo_skips_history(self):
        repo = {"id": 1, "name": "test", "pushed_at": "p", "updated_at": "u", "default_branch": "main"}
        entry = {"checked": "2026-12-01T00:00:00Z", "pushed": "p", "updated": "u",
                 "branch": "main", "commits": {}, "prs": {}}
        state = {"repos": {"1": entry}, "last_sync": entry["checked"]}
        with patch.object(a, "changed_pr_repos", return_value=set()), \
             patch.object(a, "branch_commits") as branch, patch.object(a, "scan_prs") as prs:
            self.assertEqual(a.scan(state, [repo], datetime(2026, 12, 1, 1, tzinfo=timezone.utc))[1:3], (0, 0))
            branch.assert_not_called()
            prs.assert_not_called()

    def test_pr_only_update_without_push(self):
        repo = {"id": 1, "name": "test", "pushed_at": "p", "updated_at": "u", "default_branch": "main"}
        entry = {"checked": "2026-12-01T00:00:00Z", "pushed": "p", "updated": "u",
                 "branch": "main", "commits": {}, "prs": {}}
        state = {"repos": {"1": entry}, "last_sync": entry["checked"]}
        with patch.object(a, "changed_pr_repos", return_value={"test"}), \
             patch.object(a, "branch_commits") as branch, patch.object(a, "scan_prs") as prs:
            self.assertEqual(a.scan(state, [repo], datetime(2026, 12, 1, 1, tzinfo=timezone.utc))[1:3], (1, 0))
            branch.assert_not_called()
            prs.assert_called_once()

    def test_profile_automation_ignored(self):
        entry = {"commits": {}, "prs": {}}
        a.touch_commit(entry, {"sha": "x", "author": {"login": "github-actions[bot]"},
                             "commit": {"author": {"date": "2026-12-01T00:00:00Z"}, "message": "update"}}, True, True)
        self.assertEqual(entry["commits"], {})


if __name__ == "__main__":
    unittest.main()
