# Changelog

All notable changes follow [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and Semantic Versioning. `pyproject.toml` is the version source.

## [Unreleased]

### Known defect

- Threads publishes the account's *previous* video under the current post's
  text. Observed twice on 2026-10-15: a Montserrat text went out with the
  41.7-second Key West film, and the Key West word-quiz text that followed
  went out with the 42.6-second Montserrat film. In both runs the copied
  upload matched its source by sha256, the composer's own preview was the
  correct file, and the new duration/dimension check passed, so the
  substitution happens after the single Post click, not in the editor. No
  pre-submit check can catch it. Until the upload's own completion is
  observed and the published post's media is read back, treat Threads
  publication as unverified and inspect every post by eye.

### Fixed

- Compare the composer's attached video with the probed source file before
  Post, by duration within 0.3 s and by exact pixel dimensions, and stop with
  `MEDIA_MISMATCH`. The earlier check only required a playable blob-backed
  preview, so on 2026-10-15 a post went out with this campaign's text above
  the previous campaign's video and every pre-submit check passed.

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
