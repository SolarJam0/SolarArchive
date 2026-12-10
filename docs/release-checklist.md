# Release checklist

- [x] Build RC1 Windows executable and installer on developer PC (reported).
- [x] RC2 Stage 3 Windows CI passed (reported).
- [ ] Final RC2 metadata CI passes.
- [ ] Compile final RC2 portable and installer artifacts; verify filenames and version.
- [x] Launch installed RC1 and observe clean first-run interface (reported).
- [ ] Verify RC2 upgrade over RC1 with backed-up test data; inspect the new upgrade snapshot.
- [ ] Test archive, creator, preview, export and Explorer workflows in compiled app.
- [ ] Test portable edition, file association, migration, reinstall and uninstall with backed-up data.
- [ ] Test on an independent Windows machine without Python.
- [x] Select GPL-3.0-only for project software.
- [x] Record maintainer-approved branding and demonstration-content permissions.
- [ ] Complete remaining [binary licensing gates](licensing.md), including exact bundled dependencies, notices and corresponding source.
- [ ] Review and test untrusted package handling and resource limits; obtain independent review.
- [ ] Confirm repository and binaries contain no private user data, legacy alias file or secrets.
- [ ] Publish documentation and release artifacts with SHA-256 hashes and clear unsigned-binary disclosure.
- [ ] Open public beta and collect feedback before calling the release stable.

## RC3 distribution gate

- [ ] RC3 Windows CI and clean build pass.
- [ ] Inspect native component inventory and test both editions including supported image formats.
- [ ] Verify Qt wheel provenance, exact source, complete applicable notices, build inputs and source access.
- [x] Internal RC3 build manifests verified (280 bundle files, 3 release artifacts, 70 native files).
- [ ] Complete independent compatibility/security review and confirm final artifact hashes.
- [ ] Complete source-only publication gate, including keeping unreviewed binary assets private, if launching source first.
