# Collaboration

Team-specific workflow. The root `COLLABORATION.md` (central repository with `team-NN` branches)
is official and left unchanged; the organizers' later instructions require our own fork and the
branch below.

## Branches and remotes

- Shared development and submission branch: **`BRANCH_The-Transformers`** on
  `origin = https://github.com/An4ss3/The-Transformers`.
- No feature branches. Both developers commit to `BRANCH_The-Transformers`.
- `main` stays the untouched starter baseline. Never push to `main`.
- `upstream` points to the official repository with its push URL disabled. Never push to
  upstream.
- Never force push, never `git reset --hard`, never discard someone else's uncommitted work.

## Safe synchronization

Before starting work and before every push:

```powershell
git status                      # must be clean, or commit/stash your own work first
git fetch origin
git status -sb                  # shows ahead/behind
git merge --ff-only origin/BRANCH_The-Transformers
```

If `--ff-only` fails because both sides have new commits:

```powershell
git pull --rebase origin BRANCH_The-Transformers
```

Resolve conflicts **by hand**, run the tests, then push. Never resolve conflicts automatically
(`-X ours`, `-X theirs`, `checkout --theirs` on whole files). If a conflict touches the other
developer's module or a shared contract, stop and talk first.

Before pushing:

```powershell
uv run ruff check .
uv run ruff format --check .
uv run pytest
git push origin BRANCH_The-Transformers
```

## Commits

- Atomic: one logical change per commit, tests included.
- Conventional Commits: `feat:`, `fix:`, `test:`, `docs:`, `refactor:`, `chore:`, with an
  optional scope (`feat(fraud): ...`).
- Small and frequent, pushed at least every few hours so the other developer sees changes early.
- Never commit `.env`, keys, datasets, model weights or personal data.

## Shared contract ownership

Shared files (both developers must agree before changing them):

- `src/vericlaim/core/**` (all contracts and enums)
- `src/vericlaim/evidence/**` (stores, projection, integrity, clause mapping, snapshot)
- `src/vericlaim/trust/gate.py`
- `src/vericlaim/providers/base.py`, `src/vericlaim/agents/base.py`,
  `src/vericlaim/decision/judge.py` (interfaces)
- `pyproject.toml`, `uv.lock`, `.gitignore`, `.env.example`
- `docs/SHARED_CONTRACTS.md`, `docs/ARCHITECTURE.md`, `docs/ARCHITECTURE_DECISIONS.md`,
  `docs/HANDOFF.md`
- `tests/builders.py`, `tests/conftest.py`

Rules:

1. Announce the change (message to the teammate) **before** editing a shared file.
2. Make the shared change in its own commit, with tests and the matching doc update.
3. Additive changes (new optional field, new enum value) still need a heads-up; breaking changes
   (renamed/removed field, tightened invariant) need explicit agreement.
4. The other developer pulls immediately after a shared-contract commit.

Milestone ownership (not branch ownership, not permanent personal assignment). M2 and M3 can run
in parallel on the same branch; who leads each milestone is agreed between the two developers.

| Milestone | Packages it changes |
| --- | --- |
| M2 Multimodal Evidence Extraction | `ingestion/`, `agents/` implementations, `providers/` adapters |
| M3 Reasoning & Decision Intelligence | `retrieval/`, `consistency/`, `fraud/`, `decision/` implementation, L3 validator in `trust/` |

## Dependencies and lockfile

`pyproject.toml` and `uv.lock` are shared files. To add a dependency:

1. Announce it, including why it is needed and its approximate install size.
2. Pull first (`git fetch origin` then `git merge --ff-only origin/BRANCH_The-Transformers`).
3. Add it with uv only: `uv add <package>` (runtime) or `uv add --dev <package>` (tooling).
   Never edit `uv.lock` by hand.
4. Run `uv lock --check`, `uv run pytest` and Ruff, then commit `pyproject.toml` and `uv.lock`
   **together** in a dedicated `chore(deps): ...` commit and push right away.
5. The other developer runs `uv sync` after pulling.

If `uv.lock` conflicts during a rebase: keep the other side's `pyproject.toml` changes plus yours
by hand, then regenerate with `uv lock` (do not merge lockfile lines manually), re-run the tests
and continue the rebase.

Future milestone dependencies (Gemini SDK, PyMuPDF, BM25, FastAPI, Streamlit, Pandas,
scikit-learn) are added only by the milestone that needs them.

## Integration checkpoints

1. After M1 approval: both pull, run tests, confirm the contracts.
2. M2/M3 midpoint: first agent output flows into a store that FraudDNA and BlindJudge consume.
3. End of M3: the four `CLM-SYN-*` cases run end to end.
4. 11 December morning: feature freeze, evaluation numbers, submission checklist.
