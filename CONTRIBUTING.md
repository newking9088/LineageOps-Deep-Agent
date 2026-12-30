# Contributing

Use only public or made-up data, in code, issues, tests, and screenshots. Never add employer or export-controlled material. Report security problems privately, as described in the [security policy](SECURITY.md).

## How work moves

1. Open an [issue](../../issues) with the bug or feature template. Say how you will know it works.
2. A maintainer labels it and, if it is planned, adds it to a [milestone](../../milestones).
3. Create a branch from `main`, named with the issue number and a short name.
4. Open a [pull request](../../pulls) and fill in the template. Write `Closes #<issue number>` so that merging closes the issue.
5. [CI](../../actions) runs lint and the tests.
6. A maintainer merges it, and the branch is deleted. See [Merge a pull request](docs/how-i-work.md#merge-a-pull-request).
7. Changes reach users in a [release](../../releases). See [Releasing](docs/releasing.md).

## Link a pull request to its issue

- Use `Closes`, `Fixes`, or `Resolves` in the description, followed by the issue number: `Closes #2`.
- Repeat the keyword for each issue: `Closes #2, closes #3`.
- For partial work, write `Refs #2`, which links without closing.
- A keyword in the title does not count.

## Set up

You need [uv](https://docs.astral.sh/uv/) and Python 3.11 to 3.14. To run the same checks as CI:

```bash
cd python
uv sync
uv run ruff check env_utils.py models.py test_env_utils.py
uv run python -m unittest test_env_utils -v
```

## What a good change includes

- A test that fails without the change.
- A line under `Unreleased` in [CHANGELOG.md](CHANGELOG.md), if someone running the project would notice.
- Updated docs, and a [decision record](docs/decisions/README.md) if you change how the system is designed.
- Evaluation results in the pull request, if you change prompts, the model, or retrieval.
- A short commit message that starts with a verb, such as `Add a remaining-life baseline`.

## Labels

| Label | Used for |
|---|---|
| `bug` | Something does not work as documented |
| `enhancement` | A new feature or an improvement |
| `security` | Safety, privacy, or access control |
| `observability` | Traces, metrics, logs, and dashboards |
| `evaluation` | Model quality and how it is measured |
| `documentation` | Docs only |
