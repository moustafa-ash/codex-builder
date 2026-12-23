# Codex Builder

A reusable Codex skill for delivering reviewed software changes, one verified task at a time. Inspired by [Cathryn Lavery's codex-build](https://github.com/cathrynlavery/codex-build).

## Install

Copy the complete `skills/codex-builder` directory into a supported Codex skills directory, such as `~/.agents/skills/` for user-level discovery, or `.agents/skills/` in the target repository for project-level discovery. Reload Codex if required. Prerequisites are a Codex client with native subagents, Python 3, Git, and authenticated GitHub CLI (`gh`) for remote delivery.

Invoke the skill from your repository.

```text
$codex-builder Add input validation to the signup form
$codex-builder supervised: Improve the error messages
$codex-builder fully-autonomous: Fix the failing integration tests
$codex-builder resume
```

The lead presents a plan reviewed by another Codex agent. Approve it once and the builder implements the tasks. Each successful task receives independent review, verification, and a commit. The lead delivers one pull request.

| Mode | Approval |
| --- | --- |
| Supervised | Plan and each verified task |
| Through PR (default) | Plan, then user merges the resulting pull request |
| Fully Autonomous | Plan including merge authorization; merge only when current GitHub requirements pass |

For projects without tests, the builder creates focused tests for logic and appropriate verification for other changes. Repair attempts are limited to three with escalating diagnosis. The run pauses after an unavailable reviewer fails a retry.

## Recovery and local data

Run `$codex-builder resume` in the original checkout. The local checkpoint records the plan, task progress, review evidence, check summaries, commits and delivery status. It is excluded from Git. Keep it private and avoid including secrets in commands or evidence. Inspect it before manually changing the branch during an active run. Resume checks repository state and reconciles interrupted operations.

If you need to stop, have the lead pause with a reason. To uninstall, remove the installed skill directory. Keep the target project's checkpoint until you no longer need to resume.

The Python helpers protect commits performed through their own interface. Native Codex agent separation is an orchestration rule. GitHub rules and your actual permissions remain authoritative.

## Development

Run `python -m unittest discover -s tests -v` from this repository. See [CONTRIBUTING.md](CONTRIBUTING.md).

License: MIT. See [LICENSE](LICENSE).
