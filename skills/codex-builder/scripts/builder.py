"""Local checkpoint and verification operations for the Codex Builder skill."""
import argparse
import contextlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from uuid import uuid4


class Blocked(Exception):
    """An operation needs attention before it can proceed."""


MODES = ("supervised", "through-pr", "fully-autonomous")
STATE = Path(".codex-builder/state.json")


def git(*args):
    result = subprocess.run(
        ["git", "--literal-pathspecs", *args], capture_output=True, encoding="utf-8",
        errors="replace", timeout=60,
    )
    if result.returncode:
        raise Blocked(f"Git operation failed: {args[0]} (exit {result.returncode})")
    return result.stdout


def head():
    return git("rev-parse", "HEAD").strip()


def branch():
    return git("symbolic-ref", "--short", "HEAD").strip()


def repo():
    root = Path(git("rev-parse", "--show-toplevel").strip()).resolve()
    if root != Path.cwd().resolve():
        raise Blocked("Run from the repository root.")
    return str(root)


def changes():
    status = git("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    return [(entry[:2], entry[3:]) for entry in status.split("\0") if entry]


def candidate():
    if any(code[1] != " " for code, _ in changes()):
        raise Blocked("The checkout has unstaged or untracked changes.")
    return git("write-tree").strip()


def require_clean():
    if changes():
        raise Blocked("Expected a clean checkout. Preserve existing work before proceeding.")


def validate_plan(plan):
    tasks = plan.get("tasks") if isinstance(plan, dict) else None
    if not isinstance(tasks, list) or not tasks:
        raise Blocked("The approved plan needs a nonempty tasks list.")
    seen = set()
    for task in tasks:
        if not isinstance(task, dict):
            raise Blocked("Invalid task.")
        task_id = task.get("id")
        title = task.get("title")
        paths = task.get("paths")
        checks = task.get("checks")
        if (not isinstance(task_id, str) or not task_id or task_id in seen
                or not all(c.isalnum() or c in "-_" for c in task_id)
                or not isinstance(title, str) or not title.strip() or "\n" in title
                or not isinstance(paths, list) or not paths
                or not isinstance(checks, list) or not checks):
            raise Blocked("Each task needs a unique ID, title, paths and verification commands.")
        seen.add(task_id)
        for path in paths:
            if (not isinstance(path, str) or not path or "\\" in path or ":" in path
                    or path.startswith("/") or ".." in PurePosixPath(path).parts
                    or PurePosixPath(path).parts[:1] in ((".git",), (".codex-builder",))
                    or path != PurePosixPath(path).as_posix() or path == "."):
                raise Blocked("Task paths must be normalized repository-relative paths.")
        for command in checks:
            if (not isinstance(command, list) or not command
                    or not all(isinstance(arg, str) and "\0" not in arg for arg in command)
                    or not command[0]):
                raise Blocked("Verification commands must be nonempty argument lists.")


def save(state):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=STATE.parent, delete=False
    ) as handle:
        temp = Path(handle.name)
        try:
            json.dump(state, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, STATE)
    finally:
        temp.unlink(missing_ok=True)


@contextlib.contextmanager
def lock():
    # A kernel lock is released on process exit, including a terminated run.
    with open(STATE.parent / "lock", "a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            if not handle.read(1):
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise Blocked("Another invocation is using this checkpoint.") from exc
        else:
            import fcntl

            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise Blocked("Another invocation is using this checkpoint.") from exc
        yield


def load():
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
        validate_plan(state["plan"])
        if (state["version"] != 1 or state["repo"] != repo()
                or state["branch"] != branch() or state["mode"] not in MODES
                or not isinstance(state["index"], int)
                or not 0 <= state["index"] <= len(state["tasks"]) == len(state["plan"]["tasks"])):
            raise Blocked("Checkpoint does not match this repository or branch.")
        return state
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Blocked("Missing or invalid checkpoint. Preserve it for investigation.") from exc


def expected_head(state):
    return state["tasks"][state["index"] - 1]["commit"] if state["index"] else state["base"]


def complete_commit(state, sha):
    state["tasks"][state["index"]]["commit"] = sha
    state["index"] += 1
    state["pending_commit"] = None
    state["paused"] = None


def reconcile(state):
    current = head()
    pending = state["pending_commit"]
    if pending:
        if current == pending["parent"]:
            # No commit happened. Require the original checks again before retrying.
            task = state["tasks"][state["index"]]
            task.update(checked=False, review=None)
            state["pending_commit"] = None
        else:
            parent = git("rev-parse", "HEAD^").strip()
            tree = git("rev-parse", "HEAD^{tree}").strip()
            subject = git("show", "-s", "--format=%s", "HEAD").strip()
            if (parent, tree, subject) != (pending["parent"], pending["tree"], pending["message"]):
                raise Blocked("Commit outcome is ambiguous. Preserve the checkpoint and inspect Git.")
            complete_commit(state, current)
        save(state)
    if head() != expected_head(state):
        raise Blocked("Branch has changed since the checkpoint. Inspect before resuming.")


@contextlib.contextmanager
def locked_state():
    repo()
    if STATE.parent.is_symlink() or STATE.is_symlink():
        raise Blocked("The checkpoint must be local to this checkout.")
    if not STATE.is_file():
        raise Blocked("Missing checkpoint. Initialize an approved plan first.")
    with lock():
        state = load()
        reconcile(state)
        try:
            yield state
        finally:
            save(state)


def initialize(args):
    root = repo()
    if STATE.parent.is_symlink() or STATE.is_symlink():
        raise Blocked("The checkpoint must be local to this checkout.")
    if STATE.exists():
        raise Blocked("A checkpoint already exists. Resume it or archive it after completion.")
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
    validate_plan(plan)
    # Store local state outside version control without changing the shared .gitignore.
    exclude = Path(git("rev-parse", "--git-path", "info/exclude").strip())
    if subprocess.run(["git", "check-ignore", "-q", "--", ".codex-builder/state.json"]).returncode:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a", encoding="utf-8") as handle:
            handle.write("\n/.codex-builder/\n")
    if subprocess.run(["git", "check-ignore", "-q", "--", ".codex-builder/state.json"]).returncode:
        raise Blocked("The checkpoint directory must be ignored by Git.")
    if git("ls-files", "--", ".codex-builder").strip():
        raise Blocked("The checkpoint directory contains tracked files.")
    require_clean()
    base = head()
    current_branch = branch()
    if current_branch == args.base_branch:
        raise Blocked("Create a dedicated feature branch before initialization.")
    try:
        remote_url = git("remote", "get-url", "--push", args.remote).strip()
        fetch_url = git("remote", "get-url", args.remote).strip()
    except Blocked:
        remote_url = ""
        fetch_url = ""
    for url in (remote_url, fetch_url):
        parsed = urlsplit(url)
        if (parsed.password or parsed.query or parsed.fragment
                or parsed.scheme in ("http", "https") and parsed.username):
            raise Blocked("Use a credential-free remote URL and Git's credential helper.")
    STATE.parent.mkdir(exist_ok=True)
    with lock():
        if STATE.exists():
            raise Blocked("Another invocation initialized this checkpoint.")
        state = {
            "version": 1, "repo": root, "branch": current_branch, "base": base,
            "mode": args.mode or configured_mode(), "plan": plan, "index": 0,
            "tasks": [{"repairs": 0, "checked": False, "review": None, "tree": None,
                       "failure": None, "commit": None} for _ in plan["tasks"]],
            "remote": args.remote, "remote_url": remote_url, "fetch_url": fetch_url,
            "base_branch": args.base_branch,
            "delivery": {}, "final_review": None, "final_check": None,
            "pending_commit": None, "paused": None,
        }
        save(state)
        return state


def current_task(state):
    if state["index"] == len(state["tasks"]):
        raise Blocked("All implementation tasks are complete.")
    return state["plan"]["tasks"][state["index"]], state["tasks"][state["index"]]


def run_checks(commands):
    results = []
    for command in commands:
        try:
            # Output can contain credentials. Store only the command position and exit status.
            result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    shell=False, timeout=300)
            results.append(result.returncode)
        except (OSError, subprocess.TimeoutExpired):
            results.append(None)
        if results[-1] != 0:
            break
    return results


def check_task(state):
    task, record = current_task(state)
    if record["failure"]:
        raise Blocked("Record the next repair before rerunning a failed task.")
    record.update(checked=False, review=None)
    intended = [PurePosixPath(p) for p in task["paths"]]
    changed = changes()
    for _, path in changed:
        actual = PurePosixPath(path)
        if not any(actual == allowed or allowed in actual.parents for allowed in intended):
            raise Blocked(f"Unexpected change outside approved task paths: {path}")
    if not changed:
        raise Blocked("No changes to verify.")
    # Only stage paths already observed as changed. An absent planned file need not exist yet.
    unstaged = [path for code, path in changed if code[1] != " "]
    if unstaged:
        git("add", "-A", "--", *unstaged)
    tree = candidate()
    if tree == git("rev-parse", "HEAD^{tree}").strip():
        raise Blocked("No staged differences to verify.")
    results = run_checks(task["checks"])
    record["results"] = results
    record["tree"] = tree
    if results != [0] * len(task["checks"]):
        record["failure"] = "check failed"
        raise Blocked("A required check failed or could not run.")
    try:
        if candidate() != tree or head() != expected_head(state):
            raise Blocked("Verification changed the candidate.")
    except Blocked:
        record["failure"] = "verification changed the checkout"
        raise
    record["checked"] = True


def review_task(state, args):
    _, record = current_task(state)
    if not record["checked"] or record["tree"] != candidate() or record["failure"]:
        raise Blocked("Review requires the current checked candidate.")
    if not args.evidence.strip():
        raise Blocked("Record the independent review evidence.")
    record["review"] = {"verdict": args.verdict, "evidence": args.evidence, "tree": record["tree"]}
    if args.verdict == "rejected":
        record["failure"] = "review rejected"


def commit_task(state, args):
    task, record = current_task(state)
    review = record["review"]
    if (not record["checked"] or record["failure"] or not review or review["verdict"] != "approved"
            or review["tree"] != record["tree"] or candidate() != record["tree"]):
        raise Blocked("Commit requires successful checks and approval of the exact staged candidate.")
    if state["mode"] == "supervised" and not args.approved:
        raise Blocked("Supervised mode requires explicit user approval of this task.")
    parent = head()
    if parent != expected_head(state):
        raise Blocked("Parent commit changed.")
    message = f"{task['title']} [codex-builder:{task['id']}]"
    state["pending_commit"] = {"parent": parent, "tree": record["tree"], "message": message}
    save(state)
    git("commit", "-m", message)
    reconcile(state)


def final_check(state):
    if state["index"] != len(state["tasks"]):
        raise Blocked("Finish every task first.")
    state["final_check"] = state["final_review"] = None
    require_clean()
    before = head()
    commands = [command for task in state["plan"]["tasks"] for command in task["checks"]]
    results = run_checks(commands)
    require_clean()
    if head() != before or results != [0] * len(commands):
        raise Blocked("Final verification failed or the checkout changed.")
    state["final_check"] = {"head": before, "results": results}


def final_review(state, args):
    require_clean()
    if not state["final_check"] or state["final_check"]["head"] != head():
        raise Blocked("Run final checks first.")
    if not args.evidence.strip():
        raise Blocked("Record final independent review evidence.")
    state["final_review"] = {"head": head(), "verdict": args.verdict, "evidence": args.evidence}


def configured_mode():
    try:
        mode = git("config", "--local", "--get", "codex-builder.mode").strip()
    except Blocked:
        return "through-pr"
    if mode not in MODES:
        raise Blocked("Local Codex Builder mode is invalid. Set a supported mode.")
    return mode


def archive():
    repo()
    if STATE.parent.is_symlink() or STATE.is_symlink() or not STATE.is_file():
        raise Blocked("No local checkpoint is available to archive.")
    with lock():
        state = load()
        reconcile(state)
        completed = {"merged"} if state["mode"] == "fully-autonomous" else {"pr-open", "merged"}
        if state["index"] != len(state["tasks"]) or state["delivery"].get("stage") not in completed:
            raise Blocked("Complete delivery before starting a new run.")
        archive_path = STATE.parent / f"completed-{uuid4().hex}.json"
        os.replace(STATE, archive_path)
        return str(archive_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init")
    init.add_argument("plan")
    init.add_argument("--mode", choices=MODES)
    init.add_argument("--remote", default="origin")
    init.add_argument("--base-branch", default="main")
    for name in ("status", "resume", "check", "repair", "final"):
        commands.add_parser(name)
    for name in ("review", "final-review"):
        review = commands.add_parser(name)
        review.add_argument("--verdict", choices=("approved", "rejected"), required=True)
        review.add_argument("--evidence", required=True)
    commit = commands.add_parser("commit")
    commit.add_argument("--approved", action="store_true")
    pause = commands.add_parser("pause")
    pause.add_argument("--reason", required=True)
    config = commands.add_parser("config")
    config.add_argument("--mode", choices=MODES)
    commands.add_parser("archive")
    args = parser.parse_args()
    try:
        if args.command == "config":
            repo()
            if args.mode:
                git("config", "--local", "codex-builder.mode", args.mode)
            print(json.dumps({"mode": configured_mode()}))
            return 0
        if args.command == "init":
            print(json.dumps(initialize(args)))
            return 0
        if args.command == "archive":
            print(json.dumps({"archive": archive()}))
            return 0
        with locked_state() as state:
            if args.command == "check":
                check_task(state)
            elif args.command == "review":
                review_task(state, args)
            elif args.command == "commit":
                commit_task(state, args)
            elif args.command == "repair":
                _, record = current_task(state)
                if not record["failure"]:
                    raise Blocked("No failed task requires repair.")
                if record["repairs"] == 3:
                    raise Blocked("All three repair attempts are exhausted.")
                record.update(repairs=record["repairs"] + 1, failure=None, checked=False, review=None)
            elif args.command == "pause":
                state["paused"] = args.reason
            elif args.command == "resume":
                state["paused"] = None
                if state["index"] < len(state["tasks"]):
                    _, record = current_task(state)
                    if record["checked"]:
                        try:
                            unchanged = candidate() == record["tree"]
                        except Blocked:
                            unchanged = False
                        if not unchanged:
                            record.update(checked=False, review=None)
            elif args.command == "final":
                final_check(state)
            elif args.command == "final-review":
                final_review(state, args)
            print(json.dumps(state))
        return 0
    except (Blocked, OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
