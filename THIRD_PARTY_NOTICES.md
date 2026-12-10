# Third-party notices — distribution obligations remain open

SolarArchive uses third-party software under its respective licenses. The application's GPL-3.0-only license does not replace those licenses. The following is an upstream overview, not an inventory of a particular executable. For each Windows build, consult `third-party-notices/inventory.txt`, `build-environment.json`, `bundle-files.sha256`, and the collected license files in that directory. Some libraries are embedded or bundled transitively and may not appear in Python package metadata.

| Component | Upstream licensing overview | Reference |
| --- | --- | --- |
| CPython 3.13 | PSF license and accompanying third-party terms | https://docs.python.org/3.13/license.html |
| PySide6 / Shiboken / Qt | LGPLv3 or GPLv3 for applicable open-source modules; some Qt modules are GPL-only; other terms may apply | https://doc.qt.io/qtforpython-6/ and https://doc.qt.io/qt-6/licensing.html |
| Pillow | MIT-CMU / PIL license; bundled codecs and native libraries have additional terms | https://github.com/python-pillow/Pillow/blob/main/LICENSE |
| Watchdog | Apache 2.0 | https://github.com/gorakhargosh/watchdog/blob/master/LICENSE |
| PyInstaller | GPL with special distribution exception; some files Apache 2.0 | https://pyinstaller.org/en/stable/license.html |
| Inno Setup (build tool and installer stub) | Version-specific Inno Setup license | https://jrsoftware.org/isinfo.php |

The build process collects available distribution notices, Python's installed license and available Inno Setup license files. Missing or incomplete notices must be obtained from the exact upstream releases. The presence of this document is not evidence that all required notices have been supplied.

## Source availability and redistribution

Project source repository: https://github.com/SolarJam0/SolarArchive

Before distributing binaries, offer the complete corresponding source for the exact covered build under GPLv3 section 6, including required build scripts and covered library source, with equivalent access at no extra charge if using the network-download method. Review exact Qt/PySide/Shiboken module licenses, corresponding source, notices and any applicable LGPL replacement/relinking conditions. The repository's automatically generated source ZIP alone may not include the necessary third-party source. Follow the release checklist in `docs/licensing.md` and keep distribution private until it is complete. A private link does not satisfy source availability for recipients who cannot access it.

## RC3 build records

The lean build uses PySide6-Essentials rather than the full PySide6 metapackage. `LICENSE-LGPL-3.0.txt` is supplied with the project GPLv3 text; it does not replace component-specific notices. `third-party-notices/native-components.tsv` records native files, and `source-candidates.json` provides version-specific upstream source candidates, not a certified complete corresponding-source offer. `SolarArchive-Application-Source-1.0.0-rc3.zip` contains project files only; covered third-party sources and build inputs must be verified and made available separately.

## RC3 evidence record

The reviewed internal RC3 build identifies source commit `a8682a7e01f6dcbbc8c896cd808497ebce009a3b` and Python 3.13.17 on Windows AMD64. The maintainer-supplied collector verified 280 bundle files, three release artifacts and 70 native-file hashes without mismatches. Of the latter, 69 matched installed dependency files; the remaining file was SolarArchive.exe. This establishes consistency with the recorded manifest, not upstream authenticity or license clearance.

The actual bundle contains Qt/PySide6 Essentials and Shiboken 6.12.1, OpenSSL 3.5.9 and SQLite 3.50.4 from the CPython installation, Pillow 13.0.0 extensions, and Microsoft Visual C++ runtime DLLs originating from CPython and Qt wheels. Pillow's installed build reports libimagequant disabled; its bundled imaging extension matched the installed file. The exact Mesa software renderer version is not established by the evidence. Refer to [the detailed evidence and release gates](docs/licensing.md) in the source repository. Do not present candidate URLs or this notice as a completed corresponding-source offer.
