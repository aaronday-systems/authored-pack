# Contributing

Run the contributor check from the repository root. It accepts a dirty worktree and checks for tracked changes introduced by the run.

```sh
bash scripts/release_check.sh
```

For a release candidate, use `bash scripts/release_check.sh --release-clean`. The [CI matrix](.github/workflows/ci.yml) lists the tested Python versions.

Keep each pull request focused. Describe compatibility and trust-boundary changes for existing packs and downstream consumers. Include a regression test for behavior changes and update the affected operator guidance.
