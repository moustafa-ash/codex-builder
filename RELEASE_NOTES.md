# Release notes

## 0.1.0

Initial Codex Builder skill. Includes native lead, builder and reviewer delegation, three autonomy modes, a three-attempt repair process, test and review gated task commits, resumable local checkpoints, and GitHub delivery reconciliation.

The included CI workflow runs the standard-library integration suite on Windows and Linux with Python 3.11 and 3.14. See the README for how to install and use the skill and the tests for the verified failure scenarios.

## Verification

- Windows with Python 3.14: all 21 local Git scenarios and nine simulated GitHub scenarios passed across the original and corrected test runs.
- Ubuntu WSL: all 30 tests passed in one run.
- Skill frontmatter validator passed under Ubuntu.
- A separate Codex lead, builder and reviewer completed the local title-validation sample. Four application tests passed, one verified task commit was created, resume preserved the commit, and the independent final review approved the result.
- A push to a disposable local bare Git repository passed.

Live GitHub PR and merge verification is pending. GitHub CLI is unavailable on the Windows host, and a real GitHub test repository was outside the approved live-test scope. Codex skill discovery from a fresh user installation and the hosted CI matrix remain unverified.
