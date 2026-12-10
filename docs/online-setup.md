# RC3 online setup candidate

This is a separate source-based distribution, not a replacement for the frozen offline RC3 builds. It contains SolarArchive source, assets and setup scripts, not Python, Qt, Pillow, Watchdog or Microsoft runtime binaries. The Inno Setup installer contains its own setup engine; retain its license and notices, verify the actual compiler terms and inspect the final payload before publication. Build inputs are explicitly allowlisted.

## First run

Windows 10/11 x64, a writable local folder and internet access are required. Open `Launch SolarArchive.cmd` and approve the first-run download. The script obtains CPython's official embedded ZIP directly from Python.org, and the exact Windows wheels from PyPI's official file host. The pinned SHA-256 values are checked before extraction or execution. The Python runtime and wheels are installed locally in `runtime/`; no global Python installation is changed. Subsequent launches require no network. No account or subscription is required. The launcher uses PowerShell's process-only execution-policy override for the supplied local setup script; it does not change system policy. Windows or organizational security policy can still prevent execution; do not disable system security controls.

The installed edition uses a separate per-user folder (`%LOCALAPPDATA%\Programs\SolarArchiveOnline`) and a distinct installer identity. The portable edition uses its extracted folder. Both use a new archive there, not the existing frozen application's archive. Do not copy an open archive or overwrite the original. Close SolarArchive before moving the portable folder. Uninstall does not intentionally remove downloaded runtimes or user-created data; back up before removing remaining folders. A Windows runtime prerequisite may be required on a clean machine; obtain it directly from Microsoft, not a rehosted DLL. The setup does not install or redistribute Microsoft's separate redistributable package.

Do not redistribute a folder after first-run setup: it then contains third-party binaries and is subject to their redistribution requirements. The original source-only ZIP is the shareable candidate. The original frozen offline installer and ZIP remain internal until their compliance gate is satisfied. Direct client downloads reduce our own binary redistribution scope; they are not a blanket legal certification. Review actual package terms and installer payload before publishing.

## Build

From a clean repository checkout with the patch committed, use existing Python 3.13 and Inno Setup:

```powershell
& .\.venv-release\Scripts\python.exe build_online.py
```

Use `--zip-only` if the installer compiler is unavailable. `--iscc` accepts the full path of ISCC.exe. Outputs are under `release/online-*`. The build creates a source-only portable bootstrap ZIP, online setup EXE (if compiled), and SHA256SUMS.txt. The same source and scripts are included with both. No binaries from the frozen RC3 release are copied into these packages. The source-only archive also includes the original build scripts and their instructions; the offline build command is not the online setup build command.

## Verify before public release

1. Run `python -m unittest -v test_online` and the existing regression suite; check the ZIP includes only the allowlisted source and assets (and the Inno notice when applicable).
2. On a clean Windows x64 machine or disposable VM without a developer Python environment, test the online installer and the portable ZIP separately. Approve downloads, confirm a working window, import disposable images, publish/import the sample universe, close and relaunch with networking disabled.
3. Test cancelling setup, interruption and retry, a path with spaces, relocation of the portable folder, and uninstallation without losing user data. Test the standard Windows platform plugin, not only offscreen.
4. Inspect both packages' actual contents, preserve all required source and installer notices, and verify their checksums. Publish under a distinct `v1.0.0-rc3-online.1` tag targeting the exact source commit, after the tests and review pass. Do not overwrite the original RC3 artifacts or describe this as a fully offline installer.

## Download provenance

- CPython 3.13.17 official release checksums: https://www.python.org/downloads/release/python-31317/
- Embeddable distribution guidance: https://docs.python.org/3.13/using/windows.html#the-embeddable-package
- Official wheel releases: https://pypi.org/project/PySide6-Essentials/6.12.1/ ; https://pypi.org/project/shiboken6/6.12.1/ ; https://pypi.org/project/Pillow/13.0.0/ ; https://pypi.org/project/watchdog/7.1.1/
- Microsoft runtime: https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist
- Installer terms: https://jrsoftware.org/isinfo.php

The exact filenames and hashes are in `online/runtime-lock.json`. These are fixed release-specific inputs, not a permanent recommendation to use these versions without security review. The Windows bootstrap and compiler need actual Windows verification.
