# Rules for changes

`docs/v2-specification.md` says what the app should do. `legacy/` is version 1: do not change it, only carry parts over.

## Where things are

| Path | Content |
| --- | --- |
| `src/blutbild_buddy/access.py` | Who may do what |
| `src/blutbild_buddy/api/` | Addresses of the server |
| `src/blutbild_buddy/app.py` | Protection that applies to every request |
| `src/blutbild_buddy/models.py`, `migrations/` | Tables and their upgrades |
| `web/src/` | Interface, built into `src/blutbild_buddy/web/` |
| `tests/`, `web/e2e/` | Tests of the server, and in a real browser |

## Rules

- Every address uses exactly one rule from `access.py`. `tests/test_access.py` finds every new address by itself.
- No access gives the same answer as not existing: `not_found`.
- Refusals are codes from `problems.py`. The interface has a German and an English sentence for each one.
- Logs, the activity log and errors never contain names of people, values or anything that was typed in.
- Texts for people are in `texts.en.ts` and `texts.de.ts`, always in both. German uses “du”.
- A status is never shown by colour alone.
- Only invented people in tests and pictures, such as “Alex Sample”.
- The app must run on a NAS with 2 GB of memory and a processor without AVX. No pandas, no polling on the server, no writes to the disk while nobody uses it.
- New parts need a licence from `src/blutbild_buddy/allowed_licences.json`. GPL, LGPL and AGPL are not allowed.
- After a change to `models.py`, add a migration. Never edit one that is already on GitHub.

## Checks

```bash
uv run pytest -q
```

```bash
uv run ruff check .
```

```bash
cd web && npm run build && npm test
```

Version 1, in an environment with `legacy/requirements.txt`:

```bash
cd legacy && python -m pytest -q
```
