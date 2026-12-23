"""GitHub delivery scenarios with an in-memory command runner and remote."""

import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] /
                       "skills" / "codex-builder" / "scripts"))
from delivery import DeliveryBlocked, deliver, github_repository


HEAD = "a" * 40
BASE = "b" * 40
REPOSITORY = "owner/project"
URL = f"https://github.com/{REPOSITORY}.git"
BRANCH = "codex-builder/demo"


def state(mode="through-pr"):
    return {
        "remote": "origin", "remote_url": URL, "fetch_url": URL,
        "base_branch": "main", "base": BASE, "branch": BRANCH, "mode": mode,
        "index": 1, "pending_commit": None,
        "plan": {"title": "Fix bug", "tasks": [
            {"id": "bug", "title": "Fix bug", "checks": [["python", "-m", "unittest"]]}
        ]},
        "final_review": {"head": HEAD, "verdict": "approved"},
        "final_check": {"head": HEAD, "results": [0]},
        "delivery": {},
    }


class FakeRemote:
    def __init__(self):
        self.calls = []
        self.saved = []
        self.pushed = None
        self.base = BASE
        self.pr = None
        self.fail_after = None
        self.fail_before = None
        self.status = ""
        self.repository = {
            "full_name": REPOSITORY, "permissions": {"push": True},
            "allow_merge_commit": True,
        }
        self.detail = {
            "headRefOid": HEAD, "state": "OPEN", "isDraft": False,
            "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN",
            "reviewDecision": "APPROVED", "statusCheckRollup": [],
        }

    def save(self, checkpoint):
        self.saved.append(copy.deepcopy(checkpoint["delivery"]))

    def after(self, action):
        if self.fail_after == action:
            self.fail_after = None
            raise DeliveryBlocked("Simulated lost response after mutation.")
        return ""

    def run(self, *args):
        self.calls.append(args)
        if args[:3] == ("git", "branch", "--show-current"):
            return BRANCH
        if args[:2] == ("git", "status"):
            return self.status
        if args[:2] == ("git", "rev-parse"):
            return HEAD
        if args[:3] == ("git", "remote", "get-url"):
            return URL
        if args[:2] == ("git", "ls-remote"):
            ref = args[-1]
            sha = self.base if ref == "refs/heads/main" else self.pushed
            return f"{sha}\t{ref}" if sha else ""
        if args[:2] == ("git", "push"):
            if self.fail_before == "push":
                raise DeliveryBlocked("Simulated rejected push.")
            self.pushed = HEAD
            return self.after("push")
        if args[:3] == ("gh", "api", f"repos/{REPOSITORY}"):
            if self.fail_before == "auth":
                raise DeliveryBlocked("Simulated authentication failure.")
            return json.dumps(self.repository)
        if args[:3] == ("gh", "api", f"repos/{REPOSITORY}/pulls/11"):
            return json.dumps(self.pr)
        if args[:4] == ("gh", "api", "--method", "GET"):
            return json.dumps([[self.pr]] if self.pr else [[]])
        if args[:3] == ("gh", "pr", "create"):
            self.pr = {
                "number": 11, "html_url": f"https://github.com/{REPOSITORY}/pull/11",
                "state": "open", "merged": False,
                "head": {"repo": {"full_name": REPOSITORY}, "ref": BRANCH, "sha": HEAD},
                "base": {"repo": {"full_name": REPOSITORY}, "ref": "main"},
            }
            return self.after("pr")
        if args[:3] == ("gh", "pr", "view"):
            return json.dumps(self.detail)
        if args[:3] == ("gh", "pr", "merge"):
            self.pr.update(state="closed", merged=True)
            self.pushed = None
            return self.after("merge")
        raise AssertionError(f"Unexpected command: {args}")

    @property
    def mutations(self):
        return [args for args in self.calls if args[:2] == ("git", "push")
                or args[:3] in {("gh", "pr", "create"), ("gh", "pr", "merge")}]


class TestDelivery(unittest.TestCase):
    def deliver(self, remote, checkpoint):
        return deliver(checkpoint, run=remote.run, persist=remote.save)

    def test_supervised_and_through_pr_leave_pr_open_and_resume_without_duplicates(self):
        for mode in ("supervised", "through-pr"):
            with self.subTest(mode=mode):
                remote = FakeRemote()
                checkpoint = state(mode)
                result = self.deliver(remote, checkpoint)
                self.assertEqual(result["stage"], "pr-open")
                self.assertEqual(len(remote.mutations), 2)
                self.deliver(remote, checkpoint)
                self.assertEqual(len(remote.mutations), 2)

    def test_all_three_mutations_reconcile_after_lost_response(self):
        remote = FakeRemote()
        checkpoint = state("fully-autonomous")
        for action, intent in (("push", "push-intent"), ("pr", "pr-intent"), ("merge", "merge-intent")):
            with self.subTest(action=action):
                remote.fail_after = action
                with self.assertRaises(DeliveryBlocked):
                    self.deliver(remote, checkpoint)
                self.assertEqual(remote.saved[-1]["stage"], intent)
        self.assertEqual(self.deliver(remote, checkpoint)["stage"], "merged")
        self.assertEqual(len(remote.mutations), 3)
        self.assertIn("--match-head-commit", remote.mutations[-1])
        self.assertIn(HEAD, remote.mutations[-1])

    def test_autonomous_pending_ci_blocks_then_resumes(self):
        remote = FakeRemote()
        checkpoint = state("fully-autonomous")
        remote.detail["statusCheckRollup"] = [
            {"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": ""}
        ]
        with self.assertRaises(DeliveryBlocked):
            self.deliver(remote, checkpoint)
        self.assertEqual(len(remote.mutations), 2)
        remote.detail["statusCheckRollup"][0].update(status="COMPLETED", conclusion="SUCCESS")
        self.assertEqual(self.deliver(remote, checkpoint)["stage"], "merged")
        self.assertEqual(len(remote.mutations), 3)

    def test_autonomous_blocks_protected_branch_or_stale_head(self):
        for key, value in (("mergeStateStatus", "BLOCKED"), ("headRefOid", BASE),
                           ("reviewDecision", "REVIEW_REQUIRED")):
            with self.subTest(key=key):
                remote = FakeRemote()
                checkpoint = state("fully-autonomous")
                remote.detail[key] = value
                with self.assertRaises(DeliveryBlocked):
                    self.deliver(remote, checkpoint)
                self.assertEqual(len(remote.mutations), 2)

    def test_no_mutation_for_stale_review_dirty_tree_remote_divergence(self):
        for scenario in ("review", "check", "failed-check", "dirty", "remote", "branch"):
            with self.subTest(scenario=scenario):
                remote, checkpoint = FakeRemote(), state()
                if scenario == "review":
                    checkpoint["final_review"]["head"] = BASE
                elif scenario == "check":
                    checkpoint["final_check"]["head"] = BASE
                elif scenario == "failed-check":
                    checkpoint["final_check"]["results"] = [1]
                elif scenario == "dirty":
                    remote.status = " M unrelated.txt"
                elif scenario == "remote":
                    checkpoint["remote_url"] = URL.replace("project", "other")
                elif scenario == "branch":
                    remote.pushed = BASE
                with self.assertRaises(DeliveryBlocked):
                    self.deliver(remote, checkpoint)
                self.assertEqual(remote.mutations, [])

    def test_auth_and_push_failure_can_resume(self):
        remote, checkpoint = FakeRemote(), state()
        remote.fail_before = "auth"
        with self.assertRaises(DeliveryBlocked):
            self.deliver(remote, checkpoint)
        self.assertEqual(remote.mutations, [])
        remote.fail_before = "push"
        with self.assertRaises(DeliveryBlocked):
            self.deliver(remote, checkpoint)
        self.assertEqual(remote.saved[-1]["stage"], "push-intent")
        self.assertIsNone(remote.pushed)
        remote.fail_before = None
        self.assertEqual(self.deliver(remote, checkpoint)["stage"], "pr-open")

    def test_unknown_merge_permission_pauses_at_pr(self):
        remote, checkpoint = FakeRemote(), state("fully-autonomous")
        remote.repository["permissions"]["push"] = False
        with self.assertRaises(DeliveryBlocked):
            self.deliver(remote, checkpoint)
        self.assertEqual(len(remote.mutations), 2)

    def test_base_movement_blocks_merge(self):
        remote, checkpoint = FakeRemote(), state("fully-autonomous")
        remote.base = "c" * 40
        with self.assertRaises(DeliveryBlocked):
            self.deliver(remote, checkpoint)
        self.assertEqual(len(remote.mutations), 2)

    def test_remote_urls(self):
        for url in (URL, f"git@github.com:{REPOSITORY}.git",
                    f"ssh://git@github.com/{REPOSITORY}"):
            self.assertEqual(github_repository(url), REPOSITORY)
        for url in ("https://token@github.com/owner/project.git",
                    "https://github.com.evil.example/owner/project",
                    "https://github.com/owner/project?token=abc"):
            with self.assertRaises(DeliveryBlocked):
                github_repository(url)


if __name__ == "__main__":
    unittest.main()
