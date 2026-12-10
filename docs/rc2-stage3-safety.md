# RC2 Stage 3 — targeted safety review

Scope: inspection of the Stage 2 source, focused on publication import and export, private archive exports and backup handling. Not an independent or exhaustive security audit.

## Changes

- Private text exports now write a temporary sibling file, flush and sync it, and replace the destination only when writing succeeds. Archive-data destinations, linked files, and existing indexed originals (including hard-link aliases) are rejected. Reference packs and public package exports use the same destination checks. Intended ordinary replacement of an existing export remains possible.
- Reference-pack export explicitly warns that original image bytes, metadata, private lore and local paths may be included. Use the public publication workflow for sanitized distribution.
- Package validation rejects malformed Unicode in accepted text fields and presentation metadata; reuses the asset inventory during HTML sanitization and checks for cancellation between entries.
- Imports refuse to replace a mismatched existing content-addressed library copy. Remove or preserve that copy manually before retrying. Identical imports remain deduplicated.
- Daily database backup opens the source read-only and closes both connections even when opening the second connection fails.

## Existing controls reviewed

The package validator permits only recognized ZIP member paths, bounded member and total sizes, verified PNG checksums and dimensions, unique identifiers and valid references. Public HTML uses a restricted allowlist, and the reader resolves only approved package assets. Existing publication tests exercise public/private separation, cross-universe isolation, artwork approval and metadata stripping. Migration uses a staged SQLite snapshot and checks database integrity. These are useful controls, not proof of safety.

## Verification

Nine additional test methods cover protected destinations, hard-link aliases where supported, atomic replacement failure, publication destination protection, malformed Unicode, damaged-package collisions and HTML resource restrictions. The local non-Qt suite ran 46 tests successfully. Windows CI should run 48 tests, including the two creator integration tests. The UI and packaged Windows binary have not been verified in the local environment.

## Remaining risks and release checks

- Independent review, dependency vulnerability and license review, Windows installer and portable testing remain open.
- Resource exhaustion from large but valid packages, huge image archives and unusual filesystem conditions needs stress testing. The existing maximum package size is not a performance guarantee.
- These export checks are not a sandbox against hostile local processes racing filesystem changes. Original files and databases still need independent backups.
- Private exports and diagnostic logs can contain personal data. Spoilers are not secrecy and public prose can intentionally or accidentally mention private information. Checksums are not publisher signatures.
- No guarantee of protection against unknown defects in native image decoders, Qt, SQLite or other dependencies. Do not treat this review as certification.
