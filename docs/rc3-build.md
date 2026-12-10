# RC3 internal build and distribution review

RC3 is a new internal candidate, not permission to publish. It preserves the RC2 application and data format, but uses a fresh Windows x64 build environment with the Essentials-only Qt wheel. Qt PDF, Virtual Keyboard and WebEngine are intentionally excluded; QML/Quick may still be present if required transitively. Do not manually remove DLLs from a frozen bundle.

From PowerShell in the repository root (commit changes and verify CI first):

```powershell
cd C:\Github\SolarArchive
py -3.13 -m venv .venv-release
& .\.venv-release\Scripts\python.exe -m pip install --index-url https://pypi.org/simple -r requirements-release.txt
& .\.venv-release\Scripts\python.exe -m pip check
& .\.venv-release\Scripts\python.exe build_release.py
```

Use a new environment, not the RC2 virtual environment. The release dependency pins reflect the maintainer's reported RC2 build inventory, except for the removal of optional Qt packages. Do not assume pins are proof of wheel provenance, reproducibility or security. Inno Setup is found as before, or pass `--iscc` with its actual compiler path. Use `--portable-only` if you only want the portable build.

## Output

- `SolarArchive-Setup-1.0.0-rc3-x64.exe` (when Inno Setup is available)
- `SolarArchive-Portable-1.0.0-rc3-x64.zip`
- `SolarArchive-Application-Source-1.0.0-rc3.zip` (project source only, explicitly selected files; inspect before sharing)
- `SHA256SUMS.txt` (all of the above)
- `SolarArchive/third-party-notices/` (send this folder as a ZIP for review)

The build fails if explicitly unwanted native Qt components remain or if core Qt DLLs / Windows platform plugin are missing. The manifest and native component list document the actual frozen directory, not the compiled installer's embedded stub or statically linked dependencies. The application snapshot is not the complete corresponding source for all binaries.

## Before any external distribution

1. Compare native inventory with RC2, check Qt/PySide/Shiboken wheel provenance and all native libraries, and retrieve exact release source and build inputs. The source-candidates JSON is a starting point, not an assurance of correspondence. Official Qt/PySide6 6.12.1 source directories were checked during patch preparation; compare the actual build configuration, patches, and source against those binaries.
2. Collect component-specific notices, copyright attributions, and Qt SBOMs if available; verify GPL/LGPL licensing route and required conditions. License texts alone do not supply all notices. For Qt attribution references see https://doc.qt.io/qt-6/licenses-used-in-qt.html and https://doc.qt.io/qt-6/sbom.html. Review the exact wheel/source licenses and third-party native components (including Python, OpenSSL and Microsoft runtimes as applicable).
3. Provide equivalent no-charge access to complete corresponding source for the covered binaries, including required build/install scripts and any required installation information. Verify that recipients can actually obtain it and that upstream hosting remains available if used. Do not treat source-candidates.json as a completed source offer.
4. Confirm actual assets match the approved permissions recorded in COPYRIGHT.md and the fingerprints in licensing.md, independently review security and license compliance, and check that final build contains no private data.
5. Test the **freshly extracted portable edition** first on a disposable archive; verify launch, folder indexing, PNG/JPEG/GIF/WebP and other previously supported image formats, thumbnails, icon display, Unicode text, publish/import, Explorer and backups. PDF/virtual keyboard integration is not a SolarArchive feature. Then test installation/upgrade on a backed-up archive and on a separate Windows machine without Python. The same installer identity is retained; old DLLs may remain after an upgrade, so also test a fresh install. Do not delete the user data directory.
6. Only after these gates, tag the exact tested source, attach binaries/source and hashes to a new release, and verify source availability. Do not replace RC2 binaries under the old tag.

This is an engineering checklist, not legal clearance. See licensing.md.
