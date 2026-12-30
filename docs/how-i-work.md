# How I run this repository

Each change should be traceable from the reason for it to the release that shipped it: issue, milestone, pull request, CI, release.

## Conventions

| Item | Convention | Example |
|---|---|---|
| Issue title | The outcome, starting with a verb | `Predict remaining useful life with a baseline model` |
| Issue body | The problem, then `Done when:` with a check | |
| Milestone | The release it ships in | `v0.1.0` |
| Branch | The issue number and a short name | `1-set-up-workflow` |
| Pull request | One change, linked with `Closes #<number>` | `Closes #1` |
| Tag and release | `vX.Y.Z`, matching `python/pyproject.toml` | `v0.1.0` |

## From issue to release

1. I write the issue, with a label and a way to tell it is done.
2. If it is planned, I add it to a milestone.
3. I create the branch.
4. I open a pull request with `Closes #<number>`.
5. CI must pass. Merging closes the issue.
6. When the milestone is done, I [release](releasing.md) it and close the milestone.

## Merge a pull request

Merge from your machine, so that the commits keep the author and committer you set. The merge button on GitHub can record a different identity.

```bash
git switch <branch>
git fetch origin
git rebase origin/main
git push --force-with-lease
```

After CI passes:

```bash
git push origin HEAD:main
```

GitHub marks the pull request as merged and closes the linked issue.

## What this does not show

One person maintains this repository, so there is no review by a second person. In a team, I would require one.
