# Threads video publisher

`threads-publish` publishes one local video and its exact caption from a bound Threads profile through persistent Camoufox. The calling service chooses the account, request ID, input files, Public audience and AI disclosure. It owns scheduling and queueing. Each account has a private persistent profile, device fingerprint, process lock and durable SQLite request journal.

## Install

Use Python 3.12 or 3.13, `uv`, ffmpeg/ffprobe and the pinned public [`metadata-automation`](https://github.com/suenot/metadata-automation) repository.

```sh
uv sync --locked
uv run --locked python -m camoufox fetch
uv run --locked threads-publish --version
```

The checked runtime is Camoufox 0.5.7, Playwright 1.60.0 and browser `official/156.0.1-beta.34`. An optional `CAMOUFOX_EXECUTABLE_PATH` must identify that paired browser with matching `version.json`. macOS uses ordinary headless mode; Linux `--headless` uses Camoufox's virtual display. Verify startup in the target environment before unattended use.

## Bind or refresh a session

```sh
uv run --locked threads-publish login \
  --account caribbeanawesome \
  --profile-url https://www.threads.com/@caribbeanawesome \
  --display-name "Caribbean Awesome" \
  --import-firefox "$FIREFOX_PROFILE_DIR"
uv run --locked threads-publish accounts list
```

The importer uses SQLite's online backup and imports only unpartitioned, unexpired `threads.com` and `threads.net` cookies. It preserves host-only scope and cookie attributes; cookie values never enter stdout, diagnostics or Git. A busy Firefox database stops the import; close Firefox and retry with the same state directory. Firefox serves as the authorized session source; all platform checks and publication use Camoufox.

The authenticated Profile navigation, owned Edit profile button and exact display name must agree with the requested canonical profile before binding. An alias or profile cannot silently acquire another identity. To refresh an expired session, repeat `login --import-firefox` with the same identity and state directory; the journal and device fingerprint remain. A failed refresh restores the previous cookies when possible and fails before publication. If cookie transfer is unavailable, omit `--import-firefox` and complete visible Camoufox login/2FA in an interactive terminal. `--headless` is available for importing or verifying an existing session; interactive authentication should use a visible window.

## Accept the current editor

```sh
uv run --locked threads-publish accept-ui \
  --account caribbeanawesome --video /absolute/path/video.mp4 \
  --metadata-file /absolute/path/metadata.json \
  --privacy public --ai-generated
```

This command uploads a private copy, verifies the complete exact text, playable video preview, Public profile, author and optional AI content badge, and records a private screenshot. It returns `submitted: false`. It never clicks Post. Publication requires a successful acceptance for the saved account, adapter revision and paired runtime. UI changes, missing or ambiguous controls fail before Post.

## Publish from another service

```sh
uv run --locked threads-publish publish \
  --account caribbeanawesome --request-id campaign-threads-001 \
  --video /absolute/path/video.mp4 --metadata-file /absolute/path/metadata.json \
  --privacy public --ai-generated --timeout-seconds 1800
uv run --locked threads-publish status \
  --account caribbeanawesome --request-id campaign-threads-001
```

`--caption-file` is an alternative to `--metadata-file`; they are mutually exclusive. A metadata file must be a complete validated `metadata-automation` envelope with schema `1.0.0` or `2.0.0`. The publisher uses `platforms.threads.text` exactly and never appends `hashtags` again. Metadata cannot select the account, media, privacy or AI disclosure. Text is limited to 500 characters. The input is a local nonempty MP4/MOV containing H.264/H.265 video with positive dimensions/duration; prepare final media before calling the publisher. The observed editor accepted the campaign's 38.1-second 1080 × 1920 H.264/AAC master.

The alias is local; it does not switch the platform account. The Threads privacy setting must read Public before every publication. The CLI verifies visibility and never changes the account's default privacy. `--ai-generated` explicitly enables More → Add AI label and requires the separate AI content badge, excluding caption text. The campaign uses this flag for synthetic narration and score.

The unique `(account, request_id)` stores normalized arguments, exact caption and SHA-256 of the uploaded private media copy. A FULL-synchronous journal commit writes `submitting` before the only Post click. Timeouts, crashes or lost confirmation after that boundary become `uncertain`; the same ID never clicks again. Failed pre-submit requests may retry only with the same arguments and media bytes. A cached published/uncertain result requires no browser or source files.

Automatic confirmation keeps Camoufox open until the command's `--timeout-seconds` deadline because video processing can continue after the composer closes. It requires a causal mutating Threads creation response containing a single matching video author, exact caption and post code, followed by an independent read of that exact post. Its own permalink identifies the post container; author, full normalized caption and video must all be inside it. A profile-feed difference alone is insufficient. Unknown response shapes or redirected/ambiguous target pages produce `uncertain` with no guessed request URL.

The private request diagnostics include `creation-phases.jsonl` with mutation operation names, endpoint paths, HTTP statuses, public post URLs and safe error codes. They never include request bodies, headers, cookies or response text. An explicit posting error still leaves a submitted request `uncertain` until the specific post is checked.

After manually checking the specific post's author, video, complete text, AI label and Public visibility, reconcile its exact URL:

```sh
uv run --locked threads-publish reconcile \
  --account caribbeanawesome --request-id campaign-threads-001 \
  --post-url https://www.threads.com/@caribbeanawesome/post/POST_CODE \
  --confirm-matching-post
```

Reconciliation never opens the editor or clicks Post and rejects another author's URL. Do not create a new request ID or state directory to bypass an uncertain result.

## Stable machine result and private data

Every command, including help and parser errors, emits one JSON object on one stdout line. Diagnostics go to stderr. Publish/status/reconcile results contain `platform`, `account`, `request_id`, `status`, `post_url` and `error`; the error is `{code, message}` or `null`.

| Exit | Publication meaning |
| --- | --- |
| 0 | Confirmed or cached `published`. |
| 2 | Invalid input, missing login or wrong account, before Post. |
| 3 | Local/browser/UI failure before Post. |
| 4 | Submission boundary reached; outcome `uncertain`, no retry click. |

`status` returns 0 for any found record and reads without opening media or browser. Account listing and successful login return 0. The default state is `.local/`; override via `--state-dir` or `THREADS_PUBLISH_STATE_DIR`. Keep the entire state directory and journal together when moving or backing up the CLI. Stop all CLI processes before backup.

Profiles, cookie-derived data, journal, upload staging and screenshots are Git-ignored, with private file/directory permissions. Normal logs never contain cookies, full DOM or caption text. Screenshots may contain private information and require manual retention cleanup.

## Verification

```sh
uv run --locked --group dev pytest -q
THREADS_TEST_CAMOUFOX_EXECUTABLE_PATH="$CAMOUFOX_EXECUTABLE_PATH" \
  uv run --locked --group dev pytest -q tests/test_confirmation.py
```

Tests cover one-click journaling, delayed creation responses after composer closure, interrupted submission recovery, argument/media conflicts, profile lock, metadata v1/v2, cookie scope, refresh rollback and unchanged account binding. Controlled paired-browser tests exercise exact target container checks, replies/recommendations supplying misleading caption or video, redirects and AI caption collisions. Live acceptance is separate from controlled tests. This local CLI has no server deployment procedure.

The 2026-10-07 campaign passed live editor acceptance with the exact 260-character metadata text, Public profile, playable master and AI content badge. Its single submission remains `uncertain`: the first confirmation implementation closed Camoufox while the UI still showed Posting, and no exact new post URL was confirmed. That response timing is now fixed and covered by a delayed-response regression. Preserve request `word-quiz-a-miniature-threads-2026-10-07` and its state; reconcile only a verified matching post. Anonymous profile browsing showed a login prompt, so guest visibility has not been verified.
