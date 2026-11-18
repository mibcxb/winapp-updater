# winapp-updater — Design Decision Record (2026-11-18)

Status: approved by product owner. Full specification: [`docs/详细设计说明书.md`](../../详细设计说明书.md) (v1.0, 2026-11-18).

## Scope

Windows-only app update checker. Client scans installed third-party desktop apps (registry Uninstall keys + desktop shortcuts for portable apps), matches them against a server-maintained catalog, compares versions, downloads the installer from official sources after verification, and launches the installer. Server runs an AI pipeline (search + Playwright + OpenAI-compatible LLM) that locates official sites / download pages, extracts latest version and direct download URL, passes automatic gates, and publishes signed static JSON.

## Decisions

- Index + 256-way sharded catalog, Ed25519-signed, served statically; client ships with pinned public key and `key_id` allowlist.
- App identity: normalized publisher + product name + aliases + exe names; no download offered when match confidence is low.
- Only pinned official hosts allowed for pages and downloads; aggregator/mirror blacklist; per-hop redirect validation; SSRF protections.
- New version published only after 2 consecutive consistent hits; versions never decrease.
- Client: Tauri 2 + Rust core + Svelte/TS UI; no AI on the client; local state as atomically-written JSON files.
- Download verification: size → SHA-256 → WinVerifyTrust (default required); failure deletes the file, no override.
- Installers launched interactively (no silent args); MSI via `msiexec /i`; rescan after installer exits.
- Server: Python + FastAPI, worker + scheduler, Postgres-backed queue (`SKIP LOCKED`), Docker Compose; storage adapter for local dir or S3-compatible target.
- MVP scope: no Store/UWP apps, no tray, no background/silent upgrades, no client self-update.

## Milestones

M1 contracts & scaffolding (1w) → M2 server pipeline + first 50 apps (2w) → M3 client end-to-end (2w) → M4 hardening, packaging, VM acceptance (1w).

## Acceptance

≥80% of the first 50 apps correctly identified with direct download or official link; signature/host/hash checks cannot be bypassed; offline/bad-config/disk-full/UAC-cancel all have clear errors; no silent installs, no unsigned installer accepted when signature is required.
