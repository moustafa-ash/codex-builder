import json
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


HELPER = (Path(__file__).resolve().parents[1] / "skills" / "codex-builder"
          / "scripts" / "builder.py")


class BuilderTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Builder Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.write("app.txt", "original\n")
        self.write("other.txt", "untouched\n")
        self.git("add", ".")
        self.git("commit", "-m", "Initial fixture")
        self.base = self.git("rev-parse", "HEAD")
        self.git("switch", "-c", "builder/fixture")
        self.checkpoint = self.repo / ".codex-builder" / "state.json"

    def run_command(self, argv, expect=True):
        result = subprocess.run(argv, cwd=self.repo, capture_output=True,
                                text=True, encoding="utf-8", errors="replace",
                                timeout=60)
        if expect:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def git(self, *args, expect=True):
        return self.run_command(["git", *args], expect=expect)

    def builder(self, *args, expect=True):
        return self.run_command([sys.executable, str(HELPER), *args], expect=expect)

    def write(self, name, text):
        (self.repo / name).write_text(text, encoding="utf-8")

    def state(self):
        return json.loads(self.checkpoint.read_text(encoding="utf-8"))

    def start(self, mode="through-pr", check=None, extra_tasks=None):
        if check is None:
            check = "from pathlib import Path; assert Path('app.txt').read_text().strip() == 'fixed'"
        plan = {"tasks": [{"id": "fix-app", "title": "Fix application",
                           "paths": ["app.txt"],
                           "checks": [[sys.executable, "-c", check]]},
                          *(extra_tasks or [])]}
        plan_file = self.root / "plan.json"
        plan_file.write_text(json.dumps(plan), encoding="utf-8")
        mode_args = [] if mode is None else ["--mode", mode]
        self.builder("init", str(plan_file), *mode_args)

    def reviewed(self):
        self.write("app.txt", "fixed\n")
        self.builder("check")
        self.builder("review", "--verdict", "approved", "--evidence", "Verified task")

    def assert_no_commit(self):
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)

    def test_success_and_repeated_resume(self):
        self.start()
        self.reviewed()
        self.builder("commit")
        commit = self.git("rev-parse", "HEAD")
        self.assertNotEqual(commit, self.base)
        self.assertEqual(self.git("show", "HEAD:app.txt"), "fixed")
        self.assertEqual(self.git("rev-list", "--count", f"{self.base}..HEAD"), "1")
        self.builder("resume")
        self.builder("resume")
        self.assertEqual(self.git("rev-parse", "HEAD"), commit)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.git("check-ignore", ".codex-builder/state.json")
        self.assertNotIn(".codex-builder", self.git("ls-files"))
        self.builder("final")
        self.builder("final-review", "--verdict", "approved", "--evidence", "All tasks verified")

    def test_failed_check_cannot_commit(self):
        self.start()
        self.write("app.txt", "still broken\n")
        self.builder("check", expect=False)
        self.builder("commit", expect=False)
        self.assert_no_commit()
        self.assertEqual((self.repo / "app.txt").read_text().strip(), "still broken")

    def test_check_that_changes_candidate_requires_reverification(self):
        self.start(check="from pathlib import Path; Path('app.txt').write_text('changed by check')")
        self.write("app.txt", "fixed\n")
        self.builder("check", expect=False)
        self.builder("commit", expect=False)
        self.assert_no_commit()

    def test_review_is_required(self):
        self.start()
        self.write("app.txt", "fixed\n")
        self.builder("check")
        self.builder("commit", expect=False)
        self.assert_no_commit()

    def test_stale_review_is_blocked_for_changed_worktree(self):
        self.start()
        self.reviewed()
        self.write("app.txt", "modified after review\n")
        self.builder("commit", expect=False)
        self.assert_no_commit()
        self.assertEqual((self.repo / "app.txt").read_text().strip(), "modified after review")

    def test_stale_review_is_blocked_for_changed_index(self):
        self.start()
        self.reviewed()
        self.write("app.txt", "modified after review\n")
        self.git("add", "app.txt")
        self.builder("commit", expect=False)
        self.assert_no_commit()

    def test_unrelated_staged_change_is_preserved(self):
        self.start()
        self.write("app.txt", "fixed\n")
        self.write("other.txt", "user change\n")
        self.git("add", "other.txt")
        self.builder("check", expect=False)
        self.builder("commit", expect=False)
        self.assert_no_commit()
        self.assertIn("other.txt", self.git("diff", "--cached", "--name-only"))
        self.assertEqual((self.repo / "other.txt").read_text().strip(), "user change")

    def test_supervised_requires_task_approval(self):
        self.start(mode="supervised")
        self.reviewed()
        self.builder("commit", expect=False)
        self.assert_no_commit()
        self.builder("commit", "--approved")
        self.assertNotEqual(self.git("rev-parse", "HEAD"), self.base)

    def test_repair_counter_survives_resume_and_stops_at_three(self):
        self.start()
        self.write("app.txt", "broken\n")
        for attempt in range(1, 4):
            self.builder("check", expect=False)
            self.builder("repair")
            self.assertEqual(self.state()["tasks"][0]["repairs"], attempt)
            self.builder("resume")
        self.builder("check", expect=False)
        self.builder("repair", expect=False)
        self.assertEqual(self.state()["tasks"][0]["repairs"], 3)
        self.assert_no_commit()

    def test_corrupt_checkpoint_fails_closed(self):
        self.start()
        self.checkpoint.write_text("{broken", encoding="utf-8")
        self.builder("resume", expect=False)
        self.assertEqual(self.checkpoint.read_text(encoding="utf-8"), "{broken")
        self.assert_no_commit()

    def test_rejected_review_prevents_commit(self):
        self.start()
        self.write("app.txt", "fixed\n")
        self.builder("check")
        self.builder("review", "--verdict", "rejected", "--evidence", "Missing validation")
        self.builder("commit", expect=False)
        self.assert_no_commit()
        self.builder("repair")
        self.assertEqual(self.state()["tasks"][0]["repairs"], 1)

    def interrupted_commit(self):
        self.start()
        self.reviewed()
        record = self.state()
        message = "Fix application [codex-builder:fix-app]"
        record["pending_commit"] = {"parent": self.base,
                                    "tree": self.git("write-tree"),
                                    "message": message}
        self.checkpoint.write_text(json.dumps(record), encoding="utf-8")
        return message

    def test_resume_after_unrecorded_commit_does_not_duplicate_it(self):
        message = self.interrupted_commit()
        self.git("commit", "-m", message)
        commit = self.git("rev-parse", "HEAD")
        self.builder("resume")
        self.builder("resume")
        self.assertEqual(self.state()["tasks"][0]["commit"], commit)
        self.assertEqual(self.git("rev-list", "--count", f"{self.base}..HEAD"), "1")

    def test_resume_before_git_commit_does_not_lose_reviewed_work(self):
        self.interrupted_commit()
        self.builder("resume")
        if self.git("rev-parse", "HEAD") == self.base:
            self.builder("commit", expect=False)
            self.builder("check")
            self.builder("review", "--verdict", "approved", "--evidence", "Verified after interruption")
            self.builder("commit")
        self.builder("resume")
        self.assertEqual(self.git("show", "HEAD:app.txt"), "fixed")
        self.assertEqual(self.git("rev-list", "--count", f"{self.base}..HEAD"), "1")

    def test_concurrent_session_cannot_acquire_state(self):
        self.start()
        spec = importlib.util.spec_from_file_location("builder", HELPER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        old_directory = Path.cwd()
        try:
            os.chdir(self.repo)
            with module.locked_state():
                self.builder("resume", expect=False)
        finally:
            os.chdir(old_directory)
        self.builder("resume")
        self.assert_no_commit()

    def test_unexpected_branch_head_blocks_resume(self):
        self.start()
        self.git("commit", "--allow-empty", "-m", "External commit")
        external = self.git("rev-parse", "HEAD")
        self.builder("resume", expect=False)
        self.assertEqual(self.git("rev-parse", "HEAD"), external)

    def test_complete_one_task_and_resume_next(self):
        second_task = {"id": "fix-other", "title": "Fix second application",
                       "paths": ["other.txt"],
                       "checks": [[sys.executable, "-c",
                                   "from pathlib import Path; assert Path('other.txt').read_text().strip() == 'fixed second'"]]}
        self.start(extra_tasks=[second_task])
        self.reviewed()
        self.builder("commit")
        self.builder("resume")
        self.write("other.txt", "fixed second\n")
        self.builder("check")
        self.builder("review", "--verdict", "approved", "--evidence", "Verified second task")
        self.builder("commit")
        self.builder("final")
        self.assertEqual(self.git("rev-list", "--count", f"{self.base}..HEAD"), "2")

    def test_dirty_checkout_preflight_preserves_edits(self):
        self.write("other.txt", "already edited\n")
        with self.assertRaises(AssertionError):
            self.start()
        self.assertEqual((self.repo / "other.txt").read_text().strip(), "already edited")
        self.assert_no_commit()

    def test_project_mode_preference_applies_without_override(self):
        self.builder("config", "--mode", "supervised")
        self.start(mode=None)
        self.assertEqual(self.state()["mode"], "supervised")

    def test_run_override_preserves_project_mode_preference(self):
        self.builder("config", "--mode", "supervised")
        self.start(mode="through-pr")
        self.assertEqual(self.state()["mode"], "through-pr")
        self.assertEqual(json.loads(self.builder("config"))["mode"], "supervised")

    def test_no_mode_preference_defaults_to_through_pr(self):
        self.start(mode=None)
        self.assertEqual(self.state()["mode"], "through-pr")

    def test_existing_staged_deletion_is_verified(self):
        self.start(check="from pathlib import Path; assert not Path('app.txt').exists()")
        self.git("rm", "app.txt")
        self.builder("check")
        self.builder("review", "--verdict", "approved", "--evidence", "Deletion verified")
        self.builder("commit")
        self.assertNotIn("app.txt", self.git("ls-files"))


if __name__ == "__main__":
    unittest.main()
