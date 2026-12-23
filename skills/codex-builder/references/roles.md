# Agent roles

Use the session's native subagent tools. The lead remains in the main thread. Spawn a builder and a reviewer with separate task contexts. If available, use fresh context for reviews and for the final repair investigation. Do not delegate Git mutation to either agent.

## Builder brief

Include the approved task ID, requirement, allowed paths, repository conventions, acceptance criteria, and exact verification commands. Ask the builder to implement only this task, run its checks, and return changed files, commands, actual exit status, and concerns. Do not commit or change repository settings. If another change is needed outside the agreed paths, report it to the lead for a scope decision.

## Reviewer brief

Include the original request, approved plan or task, repository context, actual candidate diff or commit range and test evidence. Ask the reviewer to read affected code and callers and independently verify requirement coverage, regressions, edge cases, and missing meaningful checks. Review without making edits. Return APPROVED or REJECTED with specific findings and evidence. Approval applies only to the inspected candidate. For plan review, check order, feasibility, dependencies, file scope, and measurable acceptance criteria.

## Lead

Own the plan, approvals, checkpoints, sequencing, and Git actions. Resolve reviewer findings using evidence. If they are valid, return them to the builder. Keep the reviewer distinct even if all sessions use the same model. Treat agent verdicts as workflow evidence; real GitHub approvals and branch protection are enforced by GitHub.
