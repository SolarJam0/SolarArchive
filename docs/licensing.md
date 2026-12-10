# Licensing record and public distribution gates

## Decision and scope

Project software and documentation: GPL-3.0-only. Creative asset permissions were approved by the maintainer on December 9, 2026 (local time). The logo and icons are permitted for use and redistribution with SolarArchive without false endorsement; The Lantern Isles demo is CC0 1.0 to the extent the relevant rights are held. Personal worlds and artwork are excluded. See [LICENSE](../LICENSE), [COPYRIGHT.md](../COPYRIGHT.md) and [CONTENT_RIGHTS.md](../CONTENT_RIGHTS.md). Third-party software retains its own terms. No exclusive copyright in AI-generated artwork is claimed.

Asset fingerprints (local RC3 source snapshot; compare with actual repository files before publication):

| Asset | SHA-256 |
| --- | --- |
| `assets/logo.png` | `9afdbafa2eeea3fcf1963e4dec3db59eb7e63b25b8e094261b3dddcf56651bcb` |
| `assets/solararchive.ico` | `aebd4e277814eead4cd07707ad87d21bbc4e2552d125ba3d3ff33788dbc6a556` |
| `assets/solararchive.png` | `7960f1825941fdcd233778ae1725db5dc6172d5a0f3674645af8bcfce6068d2c` |
| `sample-world.solarworld` | `9920076e457072f72f3e4eb1d87f53c10c052f0e4a50f210b33e23c4f45f6b4f` |

## Internal RC3 evidence

Reviewed build: `1.0.0-rc3`, source commit `a8682a7e01f6dcbbc8c896cd808497ebce009a3b`, clean checkout recorded, Windows AMD64, Python `3.13.17`. Evidence: maintainer-provided `third-party-notices(1).zip` and `RC3-Evidence.json`; retain originals privately with the build. No raw diagnostic file needs to be committed. This record describes the earlier binary build, not the later documentation commit.

| Check | Result |
| --- | --- |
| Bundle manifest | 280 files checked; no missing files or mismatches |
| Release manifest | 3 artifacts checked; no missing files or mismatches |
| Native files | 70 hashes matched recorded manifest; 69 matched installed files; SolarArchive.exe is the remaining file |
| Qt / PySide6 Essentials / Shiboken | 6.12.1; full Addons package absent |
| OpenSSL / SQLite | 3.5.9 / 3.50.4; corresponding DLLs matched CPython installation |
| Pillow | 13.0.0; bundled extensions matched installed wheel files; libimagequant feature disabled |
| Microsoft runtime | 14.44.35211.0 and 14.51.36247.0; matched Qt/Shiboken and CPython installations respectively |
| Mesa software renderer | opengl32sw.dll matched PySide6 Essentials; version resource missing; exact Mesa/LLVM provenance unresolved |
| Inno Setup | Compiler hash matched build record; version resource 0.0.0.0 is not a usable compiler version |

Pillow collector features: FreeType 2.14.3, Little CMS 2.19, WebP 1.6.0, AVIF 1.4.2, libjpeg-turbo 3.2.0, zlib-ng 2.3.3, JPEG 2000 2.5.4, TIFF 4.7.2. These are reported features of the installed build, not a complete inventory of embedded dependencies in the executable. Inspect static libraries, installer payloads and exact wheel source/build records separately.

## Source-only launch gate

- [x] Select project software license and record approved demo/branding permissions.
- [ ] Verify actual source tree, asset hashes and provenance; remove anything without adequate rights, including private data, secrets, unauthorized third-party code or personal migration aliases. Inspect reachable Git history and tags, not merely the working directory.
- [ ] Keep compiled distributions private. Before switching repository visibility, remove any unreviewed binary release assets (including RC2) from the repository or retain them in a separate private location. Check all releases, pre-releases, Actions artifacts and other accessible attachments. Do not assume prerelease status makes an artifact private.
- [ ] Correct main and release tags using verified commits. Verify a clean source checkout and test instructions that install dependencies from their official upstream sources. Do not promise installer availability until the binary gate passes.
- [ ] Review source publication and rights notices, and publish the source-only project when those checks pass.

## Separate Windows binary distribution gate — not cleared

| Component | Remaining action |
| --- | --- |
| Qt / PySide6 / Shiboken | Verify exact corresponding sources, patches and build configuration for the shipped wheels and Qt DLLs. Record license route for each covered component (GPLv3 where offered, or comply with LGPLv3 if used); preserve third-party terms and module-specific notices, including image plugins and embedded code. Generic GPL/LGPL texts alone are insufficient. |
| Mesa / LLVM software renderer | Identify the exact build, component licenses and applicable notices/source obligations, or omit through a verified future build and retest. Do not delete a DLL from existing release artifacts. |
| CPython / native libraries | Reconcile Python license and third-party notices with actual OpenSSL, SQLite, libffi, bzip2, xz, expat and embedded code. SQLite is public-domain upstream; verify exact bundled version and applicable associated terms. |
| Pillow / codecs | Match the actual wheel and native components to upstream source, license and build records. Preserve applicable codec and native library notices. The libimagequant concern is substantially resolved by the disabled feature and matching extension hashes, but this is not a complete static-link audit. |
| Microsoft runtimes | Document redistribution authority under applicable terms for the exact copies, or use an authorized alternative installation arrangement in a separately verified build. Origin and hash alone are not proof of permission. |
| PyInstaller / Inno Setup | Preserve applicable license and exception; identify exact compiler release and installer-stub terms, and inspect actual embedded payload. Distinguish build-only tooling from distributed code. |
| Complete corresponding source | Verify project source against exact build commit, and provide complete corresponding source for all GPL-covered binaries, including required scripts, patches and configuration. Under GPLv3 §6(d), provide equivalent no-charge access with clear directions adjacent to binaries; continued availability is distributor's responsibility even when another server hosts source. Verify sources and links as a recipient. |
| Final packaged notices | Include all required license texts, attribution and corresponding-source directions in both distribution editions as applicable. Inspect actual archive and installed contents; test independent Windows machine, backups, upgrade, security and supported image formats. |

Existing RC3 artifacts remain unchanged and internal. The documentation update must not be represented as part of the already-built binary's exact source snapshot. If packaging or shipped notices change, use a distinct build identifier/tag and record new checksums; do not overwrite historical assets under an old tag. No fee or new commercial license is established by this evidence. This is a compliance record, not an independent legal opinion or release clearance.

## Upstream references (source candidates, not certified matching source)

- GPLv3 sections 1 and 6: https://www.gnu.org/licenses/gpl-3.0.html
- CC0 legal code: https://creativecommons.org/publicdomain/zero/1.0/legalcode
- Qt licensing: https://doc.qt.io/qt-6.12/licensing.html
- Qt third-party notices: https://doc.qt.io/qt-6/licenses-used-in-qt.html
- Qt for Python notices: https://doc.qt.io/qtforpython-6/licenses.html
- Qt obligations: https://www.qt.io/development/open-source-lgpl-obligations
- Qt 6.12.1 source candidate: https://download.qt.io/official_releases/qt/6.12/6.12.1/single/
- PySide6 6.12.1 source candidate: https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/
- Qt Mesa build information: https://wiki.qt.io/MesaLlvmpipe
- CPython licenses: https://docs.python.org/3.13/license.html
- Pillow installation/feature documentation: https://pillow.readthedocs.io/en/stable/installation/basic-installation.html
- PyInstaller exception: https://pyinstaller.org/en/stable/license.html
- Inno Setup: https://jrsoftware.org/isinfo.php
- Microsoft runtime redistribution: https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files
