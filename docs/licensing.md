# Licensing review — public distribution gate

SolarArchive adopts GNU GPL version 3 only (`GPL-3.0-only`) for project software and documentation. See [LICENSE](../LICENSE), [COPYRIGHT.md](../COPYRIGHT.md), and [CONTENT_RIGHTS.md](../CONTENT_RIGHTS.md). This selection does not resolve third-party compliance or establish rights in branding or sample assets.

## Per-build verification

- [ ] Confirm authority to license the project source and documentation, and record provenance and permissions for the included branding, icons and sample universe (including modifications/forks and redistribution). Remove or replace material without adequate rights before public distribution.
- [ ] Build from a clean, committed checkout. Record the exact source commit, version, Windows architecture, Python version, PyInstaller/hook versions and dependency versions. Record the exact Inno Setup version and its license/terms if building an installer.
- [ ] Inspect `third-party-notices/build-environment.json`, `inventory.txt`, `bundle-files.sha256` and collected license files. Compare them with the actual portable bundle and installer; inspect embedded archives and native modules too. Resolve every missing notice and identify transitive components (Qt plugins, codecs, OpenSSL, SQLite, Microsoft runtimes where present, etc.). This inventory is preliminary, not a complete SBOM.
- [ ] Review exact Qt/PySide6/Shiboken components against upstream module licensing, Qt third-party notices/SBOM, and GPL/LGPL requirements. Choose and document the applicable licensing route for each component; ensure GPL compatibility, any LGPL library replacement/relinking and reverse-engineering permissions, and all other conditions where applicable.
- [ ] Preserve all applicable license texts, copyright and attribution notices (including Python and bundled native libraries), and verify they are accessible in both editions. Check the exact Inno Setup terms and commercial-use policy if relevant.
- [ ] Provide the complete corresponding source for the exact distributed covered binaries (including covered dependencies, required scripts, modifications and required installation information where applicable), using a compliant GPLv3 section 6 method. For download distribution, place source alongside binaries or supply clear directions to equivalent no-charge access; keep it available as required. Do not rely solely on GitHub's application source archives or unverified upstream links.
- [ ] Record final artifact SHA-256 hashes, source commit and locations of corresponding source. Verify all source links and files as an unauthenticated recipient before public distribution.
- [ ] Obtain an independent licensing/security review as appropriate; do not treat this preliminary checklist as legal clearance.

## References

- GNU GPLv3: https://www.gnu.org/licenses/gpl-3.0.html (local verbatim copy in LICENSE)
- Qt obligations: https://www.qt.io/development/open-source-lgpl-obligations
- Qt licensing and SBOM information: https://doc.qt.io/qt-6/licensing.html
- PyInstaller distribution exception: https://pyinstaller.org/en/stable/license.html
- Inno Setup: https://jrsoftware.org/isinfo.php

RC3 has a distinct version and tag. See [RC3 build instructions](rc3-build.md). Keep RC2 assets unchanged. RC3 source candidate links and collected notices are preliminary; complete this checklist before external distribution.
