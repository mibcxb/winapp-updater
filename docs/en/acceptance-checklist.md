# Client Acceptance Checklist (Manual, Clean Win10 1809+ / Win11 x64)

**Language:** [中文](../验收清单.md) · [English](acceptance-checklist.md)

## 1. Scan
- [ ] On first launch, installed third-party applications are listed; Microsoft runtimes/update patches/Store components do not appear.
- [ ] Portable versions with a desktop shortcut appear in the list and show their install path.
- [ ] When portable versions with the same name are in different directories, all of them appear, each showing its own path.
- [ ] Registry entries and desktop shortcuts for the same installation appear only once.

## 2. Catalog
- [ ] Launch offline: uses the cache + banner notice, does not crash.
- [ ] After manually tampering with the cached index.json, launch: reports a configuration validation failure and does not load.
- [ ] Rejects when the catalog's generated_at is older than the cache (rollback protection).

## 3. Matching and Versions
- [ ] Applications with Chinese names/aliases can be matched (e.g., WeChat, WPS).
- [ ] Low-confidence matches show "May not be the same application".
- [ ] Versions that cannot be compared only show the official website entry; no download is offered.

## 4. Download and Installation
- [ ] The download progress bar advances and can be canceled; after cancellation, the .part file is cleaned up.
- [ ] A tampered installer causing a SHA-256 mismatch: an error is reported and the file is deleted.
- [ ] Unsigned/invalidly signed packages that are not exempted: an error is reported and the file is deleted, with no "Install anyway" entry point.
- [ ] Exempted unsigned packages with a SHA-256: show "Officially unsigned"; installation is allowed after the hash check passes.
- [ ] After download, the file carries Zone.Identifier (SmartScreen takes effect).
- [ ] Portable versions only have "Download installer", not "Download and install"; after downloading, the download directory can be opened.
- [ ] The installer launches interactively (with a UAC prompt); after canceling UAC, the application is still "Updatable".
- [ ] After installation completes, a rescan shows the updated version number.

## 5. Uninstall
- [ ] Clicking "Uninstall" for a registry application: a confirmation dialog appears; after confirming, the official uninstaller launches; after canceling UAC, the application is still in the list.
- [ ] Registry applications without `UninstallString` do not show "Uninstall".
- [ ] Clicking "Uninstall" for a portable version: after confirming, the install directory and the desktop shortcuts pointing to it go to the Recycle Bin and can be restored from it.
- [ ] When a portable version's directory matches a safety rule, the action is not performed and the blocking reason is shown.

## 6. Settings and State
- [ ] Settings remain in effect after a restart once saved (including catalog URL, signature toggle, skipped versions).
- [ ] After skipping a version, that version no longer appears in "Updatable" and can be restored from "Skipped".
- [ ] Log files are written to %LOCALAPPDATA%\winapp-updater\logs.

## 7. Installer
- [ ] Per-user installation requires no administrator rights; uninstalling leaves nothing behind.
- [ ] Older systems without WebView2 prompt to install WebView2.
