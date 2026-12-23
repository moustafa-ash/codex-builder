# Contributing

Thank you for contributing to Codex Builder.

## Develop

Use Python 3.11 or later and Git. Copy skills/codex-builder into your Codex skills directory to try changes in a separate checkout.

Run both checks from the repository root.

    python -B -m unittest discover -s tests -v
    python -B scripts/validate_skill.py

Tests use disposable Git repositories and simulated GitHub responses. Live GitHub tests require an explicitly authorized test repository.

## Submit a change

Create a branch, make a focused change, and open a pull request against main. Include the behavior changed and verification results. CI runs the test suite on Windows and Ubuntu with Python 3.11 and 3.14, and validates the skill files.

The CI required check must pass before merging. Maintainers review pull requests and resolve review conversations. Update the branch and rerun checks when changes affect the reviewed result.

Report security issues privately as described in SECURITY.md.
