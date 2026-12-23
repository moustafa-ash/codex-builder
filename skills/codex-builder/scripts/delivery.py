"""Deliver a verified Codex Builder run to its approved GitHub repository."""

import argparse
import json
from pathlib import Path
import os
import re
import subprocess
import sys
from urllib.parse import urlparse

from builder import Blocked, locked_state, save


class DeliveryBlocked(RuntimeError):
    """The run needs intervention or a later retry."""


def execute(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=120)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise DeliveryBlocked(f"{args[0]} could not complete. Check its availability and retry.") from error
    if result.returncode:
        # Remote error text can contain credentials embedded in URLs.
        raise DeliveryBlocked(f"{args[0]} command failed (exit {result.returncode}).")
    return result.stdout.strip()


def github_repository(url):
    if url.startswith("git@github.com:"):
        path = url.removeprefix("git@github.com:")
    else:
        parsed = urlparse(url)
        if (
            parsed.hostname != "github.com" or parsed.query or parsed.fragment
            or parsed.password or parsed.port
            or (parsed.scheme, parsed.username) not in {("https", None), ("ssh", "git")}
        ):
            raise DeliveryBlocked("Delivery requires an unambiguous github.com HTTPS or SSH remote.")
        path = parsed.path.lstrip("/")
    path = path.removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", path):
        raise DeliveryBlocked("Invalid GitHub repository path in remote configuration.")
    return path


def read_json(run, *args):
    try:
        return json.loads(run(*args))
    except (TypeError, ValueError) as error:
        raise DeliveryBlocked("Unexpected GitHub response. Reconcile the remote before retrying.") from error


def remote_head(run, remote, branch):
    ref = f"refs/heads/{branch}"
    lines = run("git", "ls-remote", "--heads", remote, ref).splitlines()
    if not lines:
        return None
    parts = lines[0].split()
    if len(lines) != 1 or len(parts) != 2 or parts[1] != ref:
        raise DeliveryBlocked("Remote branch identity is ambiguous.")
    return parts[0]


def find_pr(run, repository, branch, base, number):
    if number is not None:
        return read_json(run, "gh", "api", f"repos/{repository}/pulls/{number}")
    owner = repository.split("/")[0]
    pages = read_json(
        run, "gh", "api", "--method", "GET", f"repos/{repository}/pulls",
        "-f", f"head={owner}:{branch}", "-f", f"base={base}", "-f", "state=all",
        "--paginate", "--slurp",
    )
    matches = [pr for page in pages for pr in page]
    if len(matches) > 1:
        raise DeliveryBlocked("Several PRs match this branch and base. Select the correct PR before resuming.")
    if matches:
        return read_json(run, "gh", "api", f"repos/{repository}/pulls/{matches[0]['number']}")
    return None


def verify_pr(pr, repository, branch, base, head):
    if (
        pr["head"]["repo"]["full_name"].casefold() != repository.casefold()
        or pr["base"]["repo"]["full_name"].casefold() != repository.casefold()
        or pr["head"]["ref"] != branch or pr["base"]["ref"] != base
        or pr["head"]["sha"] != head
    ):
        raise DeliveryBlocked("Pull request identity or head changed. Independent review is required.")
    if pr["state"] != "open" and not pr.get("merged"):
        raise DeliveryBlocked("The matching pull request is closed without merging.")


def verify_merge_checks(run, repository, number, head):
    detail = read_json(
        run, "gh", "pr", "view", str(number), "--repo", repository, "--json",
        "headRefOid,state,isDraft,mergeable,mergeStateStatus,reviewDecision,statusCheckRollup",
    )
    if (
        detail["headRefOid"] != head or detail["state"] != "OPEN" or detail["isDraft"]
        or detail["mergeable"] != "MERGEABLE" or detail["mergeStateStatus"] != "CLEAN"
        or detail["reviewDecision"] not in ("APPROVED", "", None)
    ):
        raise DeliveryBlocked("GitHub reports changes, pending reviews, a draft, conflicts, or blocked merge.")
    checks = detail["statusCheckRollup"]
    if not isinstance(checks, list):
        raise DeliveryBlocked("Could not determine GitHub check status.")
    for check in checks:
        if check["__typename"] == "CheckRun":
            if check["status"] == "COMPLETED" and check["conclusion"] in {"SUCCESS", "NEUTRAL", "SKIPPED"}:
                continue
        elif check["__typename"] == "StatusContext" and check["state"] == "SUCCESS":
            continue
        raise DeliveryBlocked("GitHub has a pending, failed, or unknown status check.")


def pr_body(state):
    tasks = state["plan"]["tasks"]
    scope = "\n".join(
        f"- {task['title']} ({len(task['checks'])} verification command(s) passed)"
        for task in tasks
    )
    checks = state.get("final_check", {}).get("results", [])
    executables = sorted({
        command[0] for task in tasks for command in task["checks"]
        if re.fullmatch(r"[A-Za-z0-9_.-]+", command[0])
    })
    return (
        "## Scope\n" + scope
        + "\n\n## Verification\n"
        + f"- {len(tasks)} approved task(s) completed.\n"
        + f"- {len(checks)} final check(s) passed, along with independent review.\n"
        + (f"- Verification tools: {', '.join(executables)}.\n" if executables else "")
        + f"- Reviewed commit: `{state['final_review']['head']}`."
    )


def deliver(state, run=execute, persist=save, remote=None, base=None):
    """Run or reconcile delivery. A failed command keeps the recorded intent."""
    approved_remote = state["remote"]
    approved_base = state["base_branch"]
    branch = state["branch"]
    mode = state["mode"]
    if mode not in {"supervised", "through-pr", "fully-autonomous"}:
        raise DeliveryBlocked("Unknown autonomy mode.")
    if (remote and remote != approved_remote) or (base and base != approved_base):
        raise DeliveryBlocked("The remote or base differs from the approved plan.")
    if not approved_remote or approved_remote.startswith("-") or branch == approved_base:
        raise DeliveryBlocked("A dedicated feature branch and approved remote are required.")
    if state["index"] != len(state["plan"]["tasks"]) or state.get("pending_commit"):
        raise DeliveryBlocked("Complete the approved tasks before delivery.")
    if run("git", "branch", "--show-current") != branch:
        raise DeliveryBlocked("The checkout differs from the approved branch.")
    if run("git", "status", "--porcelain", "--untracked-files=all"):
        raise DeliveryBlocked("Delivery requires a clean checkout.")
    head = run("git", "rev-parse", "HEAD")
    review = state.get("final_review") or {}
    final_check = state.get("final_check") or {}
    if review.get("head") != head or review.get("verdict") != "approved":
        raise DeliveryBlocked("Independent final review is required for the current commit.")
    if (
        final_check.get("head") != head or not final_check.get("results")
        or any(result != 0 for result in final_check["results"])
        or len(final_check["results"]) != sum(len(task["checks"]) for task in state["plan"]["tasks"])
    ):
        raise DeliveryBlocked("Final verification is required for the current commit.")
    fetch_urls = run("git", "remote", "get-url", "--all", approved_remote).splitlines()
    push_urls = run("git", "remote", "get-url", "--push", "--all", approved_remote).splitlines()
    if (
        len(fetch_urls) != 1 or len(push_urls) != 1 or push_urls[0] != state["remote_url"]
        or fetch_urls[0] != state["fetch_url"]
    ):
        raise DeliveryBlocked("Remote URLs differ from the approved target or include multiple destinations.")
    repository = github_repository(push_urls[0])
    if github_repository(fetch_urls[0]).casefold() != repository.casefold():
        raise DeliveryBlocked("Fetch and push point to different GitHub repositories.")
    repo = read_json(run, "gh", "api", f"repos/{repository}")
    if repo["full_name"].casefold() != repository.casefold():
        raise DeliveryBlocked("GitHub resolved a different repository.")
    record = state.setdefault("delivery", {})
    identity = {"repository": repository, "branch": branch, "base": approved_base, "head": head}
    if record.get("identity") and record["identity"] != identity:
        raise DeliveryBlocked("Existing delivery state belongs to a different commit or target.")
    record["identity"] = identity

    # Look up the PR first in case a previous merge deleted its head branch.
    pr = find_pr(run, repository, branch, approved_base, record.get("number"))
    if pr:
        verify_pr(pr, repository, branch, approved_base, head)
        record.update(number=pr["number"], url=pr["html_url"])
        if pr.get("merged"):
            record.update(stage="merged")
            persist(state)
            return record
        persist(state)

    base_head = remote_head(run, approved_remote, approved_base)
    if not base_head:
        raise DeliveryBlocked("The approved base branch does not exist on GitHub.")
    pushed = remote_head(run, approved_remote, branch)
    if pushed is not None and pushed != head:
        raise DeliveryBlocked("The remote feature branch has a different head.")
    if pushed is None:
        if pr or record.get("stage") in {"pushed", "pr-intent", "pr-open", "merge-intent", "merged"}:
            raise DeliveryBlocked("A previously published branch is missing. Inspect before retrying.")
        record.update(stage="push-intent")
        persist(state)
        run("git", "push", "--", approved_remote, f"{head}:refs/heads/{branch}")
        if remote_head(run, approved_remote, branch) != head:
            raise DeliveryBlocked("Push outcome could not be confirmed.")
    record.update(stage="pushed")
    persist(state)

    if pr is None:
        if record.get("number"):
            raise DeliveryBlocked("A previously opened PR could not be found.")
        record.update(stage="pr-intent")
        persist(state)
        title = state["plan"].get("title") or "Codex Builder changes"
        run("gh", "pr", "create", "--repo", repository, "--head", branch, "--base",
            approved_base, "--title", title, "--body", pr_body(state))
        pr = find_pr(run, repository, branch, approved_base, None)
        if pr is None:
            raise DeliveryBlocked("PR creation could not be confirmed. Resume to reconcile.")
        verify_pr(pr, repository, branch, approved_base, head)
    record.update(number=pr["number"], url=pr["html_url"], stage="pr-open")
    persist(state)
    if mode != "fully-autonomous":
        return record

    # The latest base may contain changes outside the review's original scope.
    if remote_head(run, approved_remote, approved_base) != state["base"]:
        raise DeliveryBlocked("The base moved since planning. Inspect the combined changes before merging.")
    if not repo.get("permissions", {}).get("push"):
        raise DeliveryBlocked("GitHub did not confirm permission to merge.")
    verify_merge_checks(run, repository, pr["number"], head)
    methods = [("allow_merge_commit", "--merge"), ("allow_squash_merge", "--squash"),
               ("allow_rebase_merge", "--rebase")]
    method = next((flag for key, flag in methods if repo.get(key)), None)
    if not method:
        raise DeliveryBlocked("No repository merge method is available.")
    record.update(stage="merge-intent")
    persist(state)
    run("gh", "pr", "merge", str(pr["number"]), "--repo", repository,
        "--match-head-commit", head, method)
    pr = find_pr(run, repository, branch, approved_base, record["number"])
    verify_pr(pr, repository, branch, approved_base, head)
    if not pr.get("merged"):
        raise DeliveryBlocked("GitHub has not confirmed a completed merge.")
    record.update(stage="merged")
    persist(state)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--remote", help="Assert the approved remote name")
    parser.add_argument("--base", help="Assert the approved base branch")
    args = parser.parse_args()
    try:
        os.chdir(args.repo)
        with locked_state() as state:
            print(json.dumps(deliver(state, remote=args.remote, base=args.base), indent=2))
    except (Blocked, RuntimeError, OSError, KeyError, TypeError, ValueError) as error:
        message = str(error) if isinstance(error, (DeliveryBlocked, Blocked)) else "Invalid checkpoint or unavailable repository."
        print(f"Delivery paused: {message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
