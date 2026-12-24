# Changelog

All notable changes follow [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and Semantic Versioning. `pyproject.toml` is the version source.

## [Unreleased]

## [1.1.1] - 2026-12-25

### Fixed

- One conversation that cannot be read no longer drops the events of all those after it. The service opens the mailbox again and repeats the read; if it fails again, only the newest message of that conversation is reported.
- Deleting one of the newest conversations no longer reports an old one as new.
- On a busy account, up to 100 conversations with news at one look are reported. Before, it was 20, and the rest went by without an event.
- When a message left and the journal could not be written after that (a full disk), `send` ends with exit code 4 (`SUBMISSION_UNCERTAIN`). Before, it was 3, which means that nothing was sent.

### Changed

- The shared core is inbox-automation 0.3.4. The README says that Linux also needs `xvfb`.

## [1.1.0] - 2026-12-24

### Added

- Direct messages. The new command `threads-automation` signs in, lists
  conversations, reads and sends messages, and serves them to an inbox
  application over a local HTTP API with new-message events. It is built on
  [inbox-automation](https://github.com/suenot/inbox-automation), the core
  shared with the packages of other networks, so the API is the same. Reading
  does not mark a conversation as read. Reading was checked on the live site;
  a real send was not. See Limits in the README.
- `human` module, the copy the other packages use, for typing a message key
  by key with a varying interval.
- Record path, status and operation name — never a body — for the first 40
  same-origin API or GraphQL responses after the Post click. The 2026-10-16
  publication produced no response matching the known creation patterns, so
  the request stayed `uncertain` although the post was correct and live; the
  next run will name the endpoint that creates a post.
- Compare the composer's attached video with the probed source file before
  Post, by duration within 0.3 s and by exact pixel dimensions, and stop with
  `MEDIA_MISMATCH`. The earlier check only required a playable blob-backed
  preview, so on 2026-10-15 a post went out with this campaign's text above
  the previous campaign's video and every pre-submit check passed.

### Known defect

- Threads publishes the account's *previous* video under the current post's
  text. Observed twice on 2026-10-15: a Montserrat text went out with the
  41.7-second Key West film, and the Key West word-quiz text that followed
  went out with the 42.6-second Montserrat film. In both runs the copied
  upload matched its source by sha256, the composer's own preview was the
  correct file, and the new duration/dimension check passed, so the
  substitution happens after the single Post click, not in the editor. No
  pre-submit check can catch it. Both halves of the answer are now in place
  (see below). The first publication through them, `closer-than-la-map` on
  2026-10-16, carried its own video: the upload reported 74,623,491 bytes,
  the exact size of the requested file, and the published post read back as
  32.81 s at 720x1280 against a 32.70 s 1080x1920 source. The substitution did
  not recur, but one clean run is not yet proof that it cannot.

### Fixed

- Require this request's own media upload to finish before the Post click.
  The composer's `blob:` preview is local and proves nothing about what the
  platform holds, so the adapter now watches `rupload_igvideo` from before the
  file is handed over, and refuses to post unless a response reported the
  upload finished (`MEDIA_UPLOAD_UNCONFIRMED`), the platform did not reject it
  (`MEDIA_UPLOAD_FAILED`), and the uploaded byte count covers the requested
  file (`MEDIA_UPLOAD_MISMATCH`). A rehearsal on 2026-10-16 recorded one
  finished upload of 48 528 939 bytes, the exact size of the requested file.
- Read the published post's video back and compare it with the probed source
  by duration (2%, at least 0.75 s) and frame shape, stopping with
  `POST_MEDIA_MISMATCH`. Threads re-encodes, so exact pixel equality is not
  available here; the 15 October substitution swapped a 9-second film for a
  41.7-second one and is caught by either comparison.
- Refuse to verify a composer or a published post when the requested video was
  never probed (`MEDIA_NOT_PROBED`, `POST_MEDIA_UNVERIFIED`), instead of
  failing on a missing attribute.
- Read a published post the way Threads renders one. The post container is
  waited for rather than counted the moment its permalink appears; the text is
  matched as the ordered paragraphs Threads renders, one span each, instead of
  expecting the whole caption in a single span; and the player is read until it
  reports metadata, because the feed remounts it mid-load and a first answer
  can be `NaN`. Before this, `verify_post` could not confirm any real post.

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
