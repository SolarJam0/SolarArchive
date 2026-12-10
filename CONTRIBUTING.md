# Contributing to SolarArchive

This is an internal release candidate. The software and project documentation are licensed under GPL-3.0-only. External contributions should begin once the maintainers open the repository. By submitting a contribution for inclusion in the covered software, you offer it under that same license and should ensure you have permission to do so. Third-party and creative content require separate rights review.

## Development workflow

1. Create a branch from `main` (for example `fix/export-progress`).
2. Keep changes focused. Document any database migration or package-format change.
3. Run `python -m unittest -v test_solarworld test_release_paths test_creator test_archive_core test_archive_services test_archive_safety test_release_metadata` in the configured virtual environment.
4. Test affected GUI workflows on Windows using disposable data; never test destructive changes on the only copy of a real archive.
5. Open a pull request explaining the change, tests and known limitations.

Preserve package compatibility and private/public separation. Never execute imported content or introduce external resource fetching in the reader without security review. Do not commit user databases, personal aliases, local paths, artwork, exports, secrets, diagnostics or build outputs. Use synthetic fixtures.

The main interface is currently concentrated in `main.py`. The `archive_*` modules separate database, tags, search, lore, indexing, publishing, safe exports and maintenance logic. `solarworld.py` and `release_paths.py` handle package validation and distribution paths. Prefer small, testable modules for new functionality. Avoid unrelated rewrites.
