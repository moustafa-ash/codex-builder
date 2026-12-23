---
name: codex-builder
description: Run an approved software development plan using three Codex agent roles, independent reviews, verified task commits, resumable local checkpoints, and one GitHub pull request. Use for multi-task features or when the user requests the Codex Builder workflow or resume.
---

# Codex Builder

You are the lead. Use native Codex delegation for the builder and a separate reviewer. Never substitute your own review or the builder's approval for the independent reviewer. Read [workflow.md](references/workflow.md) for the operational sequence, [commands.md](references/commands.md) for the bundled Python helper interface, and [roles.md](references/roles.md) for agent briefs.

## Start or resume

- For a new request, inspect repository instructions, Git status, available checks, delegation, Python and (when remote delivery is requested) GitHub access. Determine the local preference or explicit run override, defaulting to Through PR. Show the mode, remote, base and scope in the reviewed plan.
- Obtain the user's approval of the reviewed plan and the intended Git actions. Use a dedicated branch from the agreed base. Preserve existing changes. Pause if the starting checkout cannot safely be isolated.
- For resume, load the existing checkpoint and reconcile the checkout before delegating further work. Reuse the saved approved plan and repair counts. Ask for approval only if required scope or authority changes.
- Support Supervised, Through PR, and Fully Autonomous. In Supervised mode ask before committing each verified task. Through PR delivers the PR for the user to merge. Fully Autonomous may merge after all required checks, reviews and permissions are confirmed; a changed head requires another review.
- Use the Python helper for checkpoint and commit operations. Only the lead runs those operations. The builder edits code and runs checks; the reviewer examines the actual diff and evidence with a separate context.
- Run tasks sequentially. Save progress after every boundary. Use the three-repair escalation described in the workflow. If independent review is unavailable, retry once and pause if still unavailable.
- After all tasks, run the combined verification and independent review, then use the delivery helper. Report the PR or blocker and the exact checkpoint state.
