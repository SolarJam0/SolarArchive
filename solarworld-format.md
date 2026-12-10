# SolarArchive .solarworld — format version 1

Implemented in SolarArchive 0.8; extended with optional presentation metadata in 0.9. The format is a ZIP container containing UTF-8 JSON and still PNG illustrations. It is data-only: it contains no executable instructions, plugins, database files, or remote resource dependencies. The app imports a separate copy; an imported universe is not merged into the editable creator database.

## Container layout

- `manifest.json` — required, exactly once.
- `assets/<64 lowercase hexadecimal characters>.png` — one member per declared asset.

No other members are allowed. The ZIP may use stored or deflated compression. Encrypted entries and symbolic links are rejected. Readers should never extract arbitrary archive paths.

## Manifest

All top-level properties in the example below are required. The optional `presentation` object described after the example was added in 0.9. Example (no artwork):

```json
{
  "format": "solararchive.world",
  "format_version": 1,
  "universe": "00000000000000000000000000000001",
  "title": "Example universe",
  "author": "Example author",
  "edition": "1.0",
  "entries": [
    {
      "id": "00000000000000000000000000000001",
      "kind": "Universe",
      "title": "Example universe",
      "status": "Established",
      "summary": "A fictional world.",
      "appearance": "",
      "body_html": "<p>Welcome.</p>",
      "external": "",
      "fields": [],
      "images": [],
      "cover": null
    }
  ],
  "relationships": [],
  "timelines": [],
  "assets": {}
}
```

- `universe` identifies the root entry. The root must have kind `Universe` and its title must match the manifest title.
- Entry IDs are 32-character lowercase hexadecimal identifiers, stable across editions. Each entry includes the text fields shown above. `fields` is an array of objects containing `name` and `value` strings. `images` is an ordered array of asset identifiers; `cover` is null or an identifier in that array.
- `relationships` contains objects with `source`, `target` (entry IDs within this package), and `label` (string).
- `timelines` contains objects with `id` (32-character lowercase hexadecimal identifier), `title`, and `events`. Each event has `entry` (entry ID), `era`, `date` (free-text labels), and `prerequisite` (another entry ID in the same timeline, or null). Array order is chronological. An entry occurs at most once per timeline.
- `assets` maps 64-character lowercase hexadecimal image identifiers to objects with `sha256` (checksum of the included PNG bytes), `width`, `height`, and `bytes` (positive integers). SolarArchive's exporter uses original image fingerprints as identifiers; these are not necessarily the checksums of the re-encoded PNG files. Asset inventory must exactly match ZIP members.
- `body_html` is a restricted HTML fragment. Links use `solarentry:<entry ID>` and images use `solarimage:<asset ID>`. Readers must sanitize markup and reject local-file paths, external resources, active content and unknown IDs. The current reader displays external references as plain text rather than opening them automatically.

## Limits and publication model

Version 0.8 applies limits of 5,000 entries, 12,000 ZIP members, 24 MiB manifest, 64 MiB per PNG, 40 million pixels per image and 1 GiB total uncompressed size. Field text is limited to 2 million characters; titles, author, edition, and labels generally to 1,000 characters. Additional arrays have bounded lengths in the validator. Duplicate JSON keys, duplicate ZIP member names and invalid references are rejected. Future format versions may change the limits.

The creator exporter includes only explicitly selected public candidate entries in the selected universe. It omits private entries, revisions, local paths, image notes, generation prompts and relationships to omitted entries. Artwork must be explicitly approved; it is re-encoded as still PNG without source metadata. Timelines and external reference text are optional. Public prose, fields, relationship labels and dates can still mention private information; creators must review them before publishing. There is no automatic spoiler redaction.

The library stores each distinct package as a local copy named by the SHA-256 of the ZIP bytes. A duplicate package does not create a second copy. Editions are not automatically merged or updated. Read-only means the app does not provide editing controls for these copies; it is not DRM or a cryptographic guarantee of authorship. Checksums detect corruption, not whether a publisher is authentic. No signing mechanism is implemented in this version.

## Optional presentation metadata (0.9)

`presentation` may be omitted; the reader falls back to the universe root summary and cover. If present, it is an object with these optional properties:

- `synopsis`: public text, at most 16,000 characters.
- `genre`: public text, at most 300 characters.
- `website`: public text, at most 2,000 characters; displayed as text, not automatically opened.
- `cover`: null or the identifier of an explicitly approved included asset.
- `guide`: an ordered array of distinct included entry IDs, at most 5,000.

All are validated on import. Missing text fields default to empty strings, missing cover to null, and missing guide to an empty array. Unknown optional properties are ignored by the 0.9 reader. The container and `format_version` remain unchanged: 0.8 packages can be read by 0.9, and the 0.8 reader ignores the optional presentation object.

Reader progress, bookmarks and recent entries are local JSON files in `archive_data/reader_state/`, keyed by the imported package digest. They are not written into the package or the creator's SQLite database. Editions continue to coexist; reader state is not migrated between editions.

## Optional reader presentation metadata (0.10)

Two backward-compatible fields are added to `presentation`:

- `theme`: one of `gold` (default), `parchment`, `crimson`, or `azure`. These are built-in reader palettes, not arbitrary CSS or executable content.
- `spoilers`: an array of distinct included entry IDs, up to 5,000. The universe root may not be marked as a spoiler. The 0.10 reader hides marked entries, their exclusive gallery assets, relationships, and timeline/guide appearances until the reader explicitly reveals spoilers. Spoiler-only assets used as the publication cover or also referenced by visible entries remain visible. Other prose, titles and artwork are not automatically redacted. Earlier readers ignore the flags; spoiler marking is not encryption or a substitute for omitting private content.

The format version remains 1. Existing packages without these fields use the gold theme and no spoiler flags. A creator can preview a temporary package using the normal validation and export pipeline without adding it to the library or recording reader progress.

Edition progress transfer is a local, explicit operation. Matching universe IDs and case-insensitive author names identify candidate source editions, but do not authenticate a publisher. Only entry IDs present in the destination edition are merged into its progress and bookmarks. Existing editions and original package bytes remain unchanged. No network update service is provided.

## Reader hardening (0.11)

The format version remains 1. The standalone `solarworld.py` module validates the
same manifest and PNG format without Qt. It additionally rejects non-finite JSON
numbers and malformed or excessively nested JSON documents, and checks physical
container size before opening it. Import copies and validates the retained bytes
with cancellable progress; it does not extract arbitrary archive paths. This is
not a full security audit or publisher authentication mechanism.
