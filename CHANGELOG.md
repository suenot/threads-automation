# Changelog

All notable changes follow [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and Semantic Versioning. `pyproject.toml` is the version source.

## [Unreleased]

## [1.0.2] - 2026-10-08

### Fixed

- Record redacted creation response phases and public post URLs in private diagnostics, and surface explicit Threads posting errors while preserving uncertain one-click requests.

## [1.0.1] - 2026-10-08

### Fixed

- Keep the browser open for causal video creation confirmation until the configured command deadline instead of ending the wait five minutes after composer closure.

## [1.0.0] - 2026-10-07

### Added

- Persistent Camoufox Threads video publishing with exact profile identity, Public audience and optional AI label checks.
- Reviewed Firefox cookie import, same-state session refresh and visible login fallback.
- Pre-submit editor acceptance, local account listing, request status and author-bound manual reconciliation.
- Durable one-click request journal, media snapshot/SHA-256, process lock and private diagnostics.
- Full validated metadata schema 1.0.0 and 2.0.0 support using `platforms.threads.text`.
- Causal creation-response confirmation with a bounded wait for background video upload, scoped exact post verification and conservative uncertainty for unknown response shapes.
- Contract and controlled Camoufox regression tests.
