# RC2 architecture audit — stage 1

Baseline: RC1 source starter kit with its Windows CI fix (user-confirmed successful workflow on main, commit 4bc33b8). This is an incremental development patch, not a new installer or release.

## Changes
- `archive_database.py`: actual creator schema, initialization, additive migrations and connection lifecycle. `main.connect()` remains a wrapper with the existing runtime paths. Failed initialization explicitly closes the connection.
- `archive_tags.py`: category catalog, assignments, aliases, merges, saved searches, and preservation of tag-linked lore galleries.
- `archive_search.py`: search/filter SQL, gallery sorting/pagination, filename suggestions and path helpers.
- `archive_lore.py`: lore schema migration, stable identifiers, revision and wiki-link helpers.
- `main.py`: imports these services; existing UI classes and remaining functions are unchanged. No new runtime dependencies or format/version changes. The application and packaging version remain RC1 until a complete RC2 release is assembled.
- CI: automatically test pushes to release branches as well as main; run the eight new headless regression tests.

## Architecture priorities
| Area | Finding | Follow-up |
| --- | --- | --- |
| UI | Versioned inheritance and large Window class combine multiple concerns | Separate creator, gallery and reader widgets gradually after GUI smoke tests |
| Database | Initialization now isolated; schema migrations still executed during connection setup | Test legacy schemas and interrupted migrations; review concurrent initialization |
| Scanner | File indexing and worker orchestration are still combined in main | Extract indexer after file-system fixtures cover missing and moved files, scan cancellation and originals preservation |
| Publishing | Validation/import is already independent; creator export remains coupled to main | Extract export and add adversarial privacy/atomicity tests |
| Reader | Isolated from editable DB; package HTML sanitized and ZIP paths constrained | Test hostile packages, resource exhaustion and renderer/link safety; check package library refresh performance |
| Backup/recovery | SQLite snapshots and preflight backup exist | Exercise failure handling, locked databases, disk-full and restoration in disposable archives |
| Release | Existing Windows packaging and CI | Validate PyInstaller discovers new modules; independently test installed and portable editions; review licensing |

This is a preliminary architectural review, not a comprehensive security audit. Remaining risks include untested concurrent publishing/indexing, destructive filesystem destinations, package resource use and graphical regressions. Do not infer release readiness from passing unit tests alone.

## Verification
- Moved function definitions compared with the original AST; all unchanged. Remaining function and class ASTs unchanged except the connection wrapper. The fresh database schema (normalized SQL whitespace) and seeded rows compared equal to RC1.
- 29 headless tests pass locally on Linux/Python 3.13: 21 existing package/backup/release tests and eight new core tests. The two Qt-dependent creator tests require Windows CI or a desktop dependency environment. No GUI or installer rebuilt/tested here.
- Before continuing, push to `release/1.0-rc2`, verify CI, and smoke-test using a disposable archive from the repository checkout, not production data. Do not merge or distribute this partial RC2 yet.
