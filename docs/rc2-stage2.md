# RC2 stage 2 — indexing and publishing extraction

Based on the Stage 1 patch; application and format versions remain unchanged.

- `archive_index.py` contains reference-based indexing, thumbnail creation, folder rules, relocation and removal. The runtime data and cache paths are explicit inputs; `main.py` retains compatibility wrappers. Worker classes and interface classes have not changed.
- `archive_publish.py` contains candidate selection, approved image selection and re-encoding, manifest generation and validated atomic publication. Shared gallery and timeline queries now live in `archive_lore.py`.
- `test_archive_services.py` adds eight tests using disposable real image files and SQLite archives. The tests cover duplicate files, unchanged originals and tags, missing/cancelled scans, cache exclusion, root relocation, public-only publication, source metadata removal, hidden artwork and failed/cancelled export preservation.
- CI now includes each test module once (Stage 1 inadvertently listed `test_archive_core` twice).

Local verification: 37 distinct headless tests passed on Linux with Python 3.13. All 33 UI and worker class definitions in `main.py` compare AST-identical to Stage 1. The two integration tests importing Qt remain for Windows CI, for 39 distinct tests in the full suite. Neither GUI nor Windows packaging has been independently verified here.

Remaining: a targeted security/data-loss review (including output destinations, concurrent operations and hostile packages), further regression tests and Windows release testing. This refactor alone is not a security audit. Use disposable archives for smoke tests and do not merge the development branch yet.
