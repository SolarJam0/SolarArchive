SOLARARCHIVE 1.0.0-rc1 — WINDOWS RELEASE CANDIDATE
Build worlds. Share worlds. Explore worlds.

EXISTING DEVELOPMENT PROJECT
Close SolarArchive. Make a full external backup of archive_data and your art.
Extract this build kit into the existing C:\Projects\SolarArchive directory.
Keep .venv, archive_data, and exports. Replace existing source files. The Python
source still uses the original project directory. Launch using Run SolarArchive.bat.
New archives start with generic tag categories rather than a particular universe.
A legacy alias companion may be supplied privately for migration. It is excluded
from the repository and public executable bundles.

BUILD ON WINDOWS X64
Install Inno Setup 6 or compatible newer version from https://jrsoftware.org/isinfo.php
(only the developer needs the compiler). In Command Prompt in the project folder:
    .venv\Scripts\python.exe -m pip install pyinstaller
    .venv\Scripts\python.exe -m unittest -v test_solarworld test_release_paths test_creator
Double-click Build Windows.bat. It creates a uniquely dated release directory
containing the portable ZIP, unpacked executable bundle and, if ISCC was found,
the installer EXE. If ISCC is installed in a nonstandard directory, run:
    "Build Windows.bat" --iscc "C:\path\to\ISCC.exe"
For a portable-only build, run "Build Windows.bat" --portable-only.
Internet access may be needed to install build dependencies. The finished app
runs offline. PyInstaller builds for the current host platform; Windows EXEs and
the installer must be compiled and tested on Windows. This build kit itself is
not a compiled executable or installer.

PORTABLE EDITION
Extract the entire portable ZIP to a writable folder (not Program Files).
Double-click SolarArchive.exe. Keep the accompanying _internal directory intact.
The portable edition stores archive_data and exports alongside its executable.
Never distribute an unpacked portable folder after using it with private data;
share only the untouched release ZIP. A portable build does not contain Python
source dependencies as separately installed software. No Python install needed.

INSTALLED EDITION
Run the setup EXE. It installs per user into %LOCALAPPDATA%\Programs\SolarArchive.
App data is kept separately in %LOCALAPPDATA%\SolarArchive\archive_data, and exports
in %LOCALAPPDATA%\SolarArchive\exports. Uninstall does not intentionally delete these
user data directories. The installer registers an optional Open with association
for .solarworld; Windows may require choosing SolarArchive as the default app.
Opening a compendium from Explorer imports a validated local copy and opens it.
If SolarArchive is already running, close it first or use the in-app Import button.

EXISTING ARCHIVE MIGRATION
On the first installed launch, select Yes when asked to copy a previous archive,
then select your old project folder (C:\Projects\SolarArchive). Close that old
version first. The copy is staged and SQLite is backed up and checked before
publication of the new data directory; existing target data is never overwritten.
Tags, lore, settings, thumbnails, imported packages and reader state are copied.
Artwork remains in its original paths. Previous exports stay in the old project.
The old project stays intact; changes to the two copies are not synchronized.
Migration is offered only before the installed archive_data directory exists.
If you choose a fresh archive, don't delete it to migrate later; keep backups and
ask for help copying data safely. Large migrations currently show a busy cursor,
not detailed progress. Upgrade snapshots are still created at startup.

RELEASE TESTS
1. Build and launch the portable edition in a clean writable directory.
2. Import sample-world.solarworld and explore it.
3. Test creator tagging, publishing, previews, reader bookmarks and exports.
4. Install on a Windows account or VM without Python; choose a fresh archive.
5. Test the installer shortcuts and the Open with association with the app closed.
6. On your own account, test migration from a backed-up legacy project.
7. Reinstall over the previous install; verify user data persists. Uninstall and
   verify the separate archive_data remains. Keep an external backup throughout.
8. Inspect the release ZIP: no creator data, exports, private alias file or .venv.

This is an unsigned release candidate. SmartScreen may warn on an unknown build.
Do not ask users to disable security protections. Before public distribution,
complete Windows tests, a security review and third-party license review; select
an actual open-source license for SolarArchive. Collected notices are preliminary,
not legal clearance. No license for the SolarArchive source is asserted by this kit.
