# Commands and checkpoint protocol

Run the helper from the target repository root. Replace `<skill>` with the absolute path to the installed skill. Run `python <skill>/scripts/builder.py --help` for command help. Use the installed Python executable name if it differs.

Prepare a dedicated branch from the approved base. Keep the plan JSON outside tracked files (for example in an existing Git-ignored directory or the system temporary folder). Include acceptance criteria and a list of exact commands in the approved plan.

```json
{
  "title": "Validate profile titles",
  "tasks": [
    {
      "id": "validation",
      "title": "Reject blank titles",
      "acceptance": ["Blank or whitespace-only titles are rejected"],
      "paths": ["app.py", "tests/test_app.py"],
      "checks": [["python", "-m", "unittest", "discover", "-s", "tests"]]
    }
  ]
}
```

One task should cover a coherent behavior and its verification. Use normalized repository-relative paths (directories are allowed). Commands are arrays of executable arguments, with no shell interpolation. Include appropriate automated or smoke checks that produce a real success or failure signal. For visual and manual verification include independently witnessed evidence in the reviewer verdict.

| Operation | Command after `python <skill>/scripts/builder.py` |
| --- | --- |
| Start approved plan | `init PLAN.json --mode through-pr --remote origin --base-branch main` |
| Inspect progress | `status` |
| Stage intended changes and check | `check` |
| Record independent review | `review --verdict approved --evidence "review summary"` |
| Record rejection | `review --verdict rejected --evidence "specific finding"` |
| Commit reviewed candidate | `commit` (add `--approved` only after actual supervised task approval) |
| Record another repair | `repair` |
| Pause | `pause --reason "reason"` |
| Recover | `resume` |
| Combined checks after all tasks | `final` |
| Record separate combined review | `final-review --verdict approved --evidence "review summary"` |

For a project-level preference use `python <skill>/scripts/builder.py config --mode through-pr` (or `supervised`, `fully-autonomous`) only when the user chooses to save it. Use `config` to inspect the preference. Explicit invocation overrides take priority. Local checkpoints are retained across sessions.

The check helper records exit status rather than raw output. If a command fails, rerun that command to diagnose it, record the repair, and recheck through the helper. Store only non-sensitive review summaries. Do not synthesize a passing verdict from a failed or missing check.

Deliver after the final checks and independent review:

```text
python <skill>/scripts/delivery.py --repo TARGET_ROOT
```

The delivery helper reads the approved target and mode from the checkpoint. Reinvoke after a recoverable error; it checks actual remote state before repeating mutations. If the outcome is ambiguous or the reviewed head changes, pause and report the problem. After delivery completes, run `python <skill>/scripts/builder.py archive` to preserve the checkpoint and allow a new plan in the same checkout.
