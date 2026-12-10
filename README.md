<p align="center"><img src="assets/logo.png" alt="SolarArchive" width="640"></p>

# SolarArchive

**Build worlds. Share worlds. Explore worlds.**

SolarArchive is a local-first Windows desktop application for organizing creative artwork, documenting fictional universes, and publishing interactive compendiums as portable `.solarworld` files. It combines an image archive, a structured worldbuilding encyclopedia, and a dedicated read-only explorer.

**Status: 1.0.0-rc3 — public source prerelease.** RC3 narrows the Qt runtime, records native components and prepares an application source snapshot. The maintainer has approved the bundled creative-asset permissions. Internal RC3 build integrity has been verified; public binary distribution remains pending third-party compliance and independent testing.

## What you can do

- **Build:** index existing artwork without moving originals, assign categorized tags, filter and search, save collections, and create lore entries, timelines, and relationships.
- **Share:** select public lore and approved illustrations, review presentation settings, and export a self-contained `.solarworld` compendium.
- **Explore:** import an isolated read-only copy of a universe, browse its lore and artwork, follow links, and keep bookmarks and exploration progress locally.

The application does not require an account, a hosted database, or a generative AI service. Network access may be required to install developer dependencies. Reader packages are data files, not executable extensions.

## Try the release candidate from source

Windows x64 and Python 3.13 are the development baseline. In Command Prompt, from the repository root:

```bat
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

You can import `sample-world.solarworld` through Universe Library to explore the fictional demonstration world. Do not use your only copy of a personal archive for testing.

## Online Windows setup (candidate)

A separate [online setup edition](docs/online-setup.md) is being tested. It downloads pinned dependencies on first launch directly from their upstream sources, then runs offline. The frozen standalone installer and portable ZIP remain pending third-party redistribution review.

## Build the Windows installer

Create a fresh `.venv-release` environment using Python 3.13 x64, install `requirements-release.txt` from PyPI, and install [Inno Setup](https://jrsoftware.org/isinfo.php). Run `Build Windows.bat`. See [RC3 build instructions](docs/rc3-build.md). Outputs are written to timestamped folders under `release/`. End users of the compiled application do not need Python. See [Windows build and migration instructions](README-v1.0.txt) for details.

## Documentation

- [Getting started](docs/getting-started.md)
- [SolarWorld file format](solarworld-format.md)
- [Contributing](CONTRIBUTING.md)
- [Security and privacy](SECURITY.md)
- [Release checklist](docs/release-checklist.md)
- [Third-party licensing review](docs/licensing.md)
- [Third-party notices](THIRD_PARTY_NOTICES.md)
- [Creative content rights](CONTENT_RIGHTS.md)
- [Changelog](CHANGELOG.md)

## Tests

```bat
.venv\Scripts\python.exe -m unittest -v test_solarworld test_release_paths test_creator test_archive_core test_archive_services test_archive_safety test_release_metadata test_distribution
```

The creator suite requires the desktop dependencies; the other suites run without Qt (Pillow is required by the image tests). Automated checks do not replace actual Windows interface and installer testing.

## License

SolarArchive software and project documentation are licensed under the [GNU GPL version 3 only](LICENSE) (`GPL-3.0-only`). See [licensing scope](COPYRIGHT.md) for separate branding permissions and the CC0 1.0 demonstration universe. Third-party components retain their own licenses. Contributions to the covered software are accepted under the same license.

Creator content is not automatically covered by the software license. See [CONTENT_RIGHTS.md](CONTENT_RIGHTS.md). The [licensing record](docs/licensing.md) separates source-only publication checks from public Windows binary distribution requirements. No public binary release is cleared by that record.
