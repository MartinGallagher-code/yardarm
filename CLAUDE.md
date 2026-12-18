# yardarm

A Turbo Vision style terminal board that runs coding agents (codex, or Claude
Code) on each project's tickets. Python 3.9 or newer, standard library only;
`README.md` is the manual and `CHANGELOG.md` the history.

## Every task is a ticket

Everything done here goes through a ticket in `MartinGallagher-code/shared_tools`,
which keeps every project's tickets as files and moves each one Backlog → In Progress
→ Review → Done (Adversarial Test only when the owner asks). Before any change:

1. Attach `MartinGallagher-code/shared_tools` with `add_repo` and push access, and
   clone it. If a clone is already here, pull it instead
   (`git -C <shared_tools clone> pull --ff-only`): a stale clone has a stale
   `CLAUDE.md` and a stale `ticket.py`.
2. Read the "Every task is a ticket" section of its `CLAUDE.md`. It sets out what each
   column requires, and none of it is optional.
3. Open the ticket with the shared_tools clone's script, not a path in this
   repository:

   ~~~bash
   <shared_tools clone>/scripts/ticket.py new <this repository's name> "Imperative title" --request "the request, in the user's own words"
   ~~~

**Every change moves the version**, however small: a pull request into `main` raises
it in every place it is written and opens `CHANGELOG.md` with that version's own
dated section, never an "Unreleased" heading left for later. CI fails a pull request
whose version is not greater than its base branch's. This file's own section on the
version says where it is written.

The board is private: never link it, or any `claude.ai` page, from this
repository or anything public made from it. Link only to public things.

## Bundles and handovers

"Bundles", "zipped bundles", or handing this repository (or a file built from
it, such as a `.pyz`) over, mean `MartinGallagher-code/shared_tools`' bundle
packets, which the owner expands with its `split.sh`: not a plain zip of the
tree, and not a wheel. Clone shared_tools and read the bundling sections of its
`CLAUDE.md` before building anything. `scripts/bundle-repo.sh` packs the whole
tree and `scripts/b64bundle.sh` a single file; the handover is a ticket under
the `shared_tools` project. A cloud (Linux) session's `base64` wraps lines
where the Mac's does not, so its packets come out about 1.3% larger for the
same tree; they expand the same (shared_tools ST-053).

## The version

Written in three places, and `tests/check_version.sh` checks that they agree:

- `pyproject.toml`, `version = "..."`: the one CI compares with the base branch
- `yardarm/__init__.py`, `__version__`
- `README.md`, the version in the title bar of the screen drawn near the top

`CHANGELOG.md` opens with that version's own section, `## X.Y.Z — YYYY-MM-DD`.

## Checks

CI (`.github/workflows/ci.yml`) runs all of these; run them before pushing:

```bash
python -m pytest -q
ruff check .
mypy yardarm
bash tests/check_version.sh
```
