# Contributing

Use an isolated repository for helper tests. Run the standard-library test suite using Python 3 and Git.

```text
python -m unittest discover -s tests -v
```

When changing orchestration, verify the skill with separate Codex builder and reviewer contexts. Exercise a successful task and a rejected candidate. Test remote mutations only on an authorized disposable repository. Document live test evidence separately from simulated checks. Keep checkpoints and secrets out of commits.
