# threads-automation

Read and answer Threads direct messages, and publish videos, from your own account: from the command line, or through a small local HTTP API.
It drives the web page of Threads itself in [Camoufox](https://github.com/daijro/camoufox), so it needs no API key.

| Command | What it does |
|---|---|
| `threads-automation` | Direct messages: list conversations, read, send, and a local HTTP service with new-message events |
| `threads-publish` | Publishing: one video with its exact text, each request at most once |

> **Know the risk.** The rules of Threads restrict automated access. Threads may ask for a verification, limit the account or suspend it. Use this only for your own account and at a human pace. It is not a tool for mass outreach: an account sends at most 40 direct messages a day unless you change that.

## Install

Needs Python 3.12 or 3.13 and [uv](https://docs.astral.sh/uv/getting-started/installation/). macOS or Linux; on Linux also `xvfb`.

```sh
git clone https://github.com/suenot/threads-automation
cd threads-automation
uv sync --locked
uv run --locked python -m camoufox fetch
uv run --locked threads-automation --version
```

Publishing also needs `ffmpeg`: `ffprobe` inspects the file.

Dependencies are pinned in `pyproject.toml` and `uv.lock`: Camoufox 0.5.7 with its paired browser `official/156.0.1-beta.34`, Playwright 1.60.0, [inbox-automation](https://github.com/suenot/inbox-automation) 0.3.4 and [metadata-automation](https://github.com/suenot/metadata-automation). An optional `CAMOUFOX_EXECUTABLE_PATH` must identify that paired browser with matching `version.json`. macOS uses ordinary headless mode; Linux `--headless` uses Camoufox's virtual display. Verify startup in the target environment before unattended use.

The two commands keep separate browser profiles, so sign in once for each one you use.

## Direct messages

### Sign in

```sh
uv run threads-automation login --account main
```

A browser window opens. Sign in there, with a Threads or an Instagram login; the window closes by itself. The password goes only to the page of Threads or Instagram.

### Command line

Every command prints one line of JSON to stdout; diagnostics go to stderr.

```sh
uv run threads-automation accounts
uv run threads-automation conversations --account main --limit 20
uv run threads-automation messages --account main --conversation 1234567890123456 --limit 20
uv run threads-automation send --account main --conversation 1234567890123456 --request-id hello-1 --text "Hello"
uv run threads-automation status --account main --request-id hello-1
uv run threads-automation logout --account main
```

| Exit code | Meaning |
|---|---|
| 0 | Done |
| 2 | Wrong input, or a sign-in is needed |
| 3 | Failed before anything was sent |
| 4 | The click on Send happened, but Threads did not confirm it or the result could not be saved. Look at the conversation; the same request is never sent again |

`messages --before MESSAGE_ID` reads the messages before that one.

A `--request-id` names one message. Once the message has left, repeating the command returns the first result and does not send twice; a request that failed before that (exit code 3) is tried again. `send --dry-run` types the message, checks it, clears the field and does not click Send.

Reading does not mark a conversation as read. Sending opens the conversation, and the read mark its page asks for is held back too. A dry run also keeps the typing notice on this computer, so nobody sees that something was typed.

### Local service

```sh
export THREADS_AUTOMATION_TOKEN="$(openssl rand -hex 24)"
uv run threads-automation serve --port 8798
```

The service keeps one headless browser open per account and listens on 127.0.0.1 only. Every request needs `Authorization: Bearer <token>`.

| Request | Answer |
|---|---|
| `GET /health` | `{status, version, core}` |
| `GET /accounts` | `{accounts: [{account, name, handle, status, error}]}`; status is `signing_in`, `starting`, `ready`, `signed_out` or `error` |
| `POST /accounts` | Opens a sign-in window for a new account: `202 {account, status}` |
| `POST /accounts/{account}/login` | Opens a sign-in window for an account that was signed out |
| `DELETE /accounts/{account}` | Deletes the session from this computer |
| `GET /accounts/{account}/conversations?limit=20` | `{conversations: [...]}`, latest first |
| `GET /accounts/{account}/conversations/{id}/messages?limit=20&before=MESSAGE_ID` | `{messages: [...]}`, newest first |
| `POST /accounts/{account}/conversations/{id}/messages` | Body `{text, request_id}`; answers `{status, message, error}` |
| `GET /events?after=CURSOR&wait=25` | Waits for new messages: `{events: [{account, conversation, message}], cursor, reset}`. `reset: true` means events may have been missed, so read the conversations again |

Errors are `{error: {code, message}}`. New messages are noticed by looking at the open page, which Threads updates itself; the conversations are asked for when the page changes, and otherwise every ten minutes.

[linkedin-automation](https://github.com/suenot/linkedin-automation), [x-automation](https://github.com/suenot/x-automation) and [instagram-automation](https://github.com/suenot/instagram-automation) serve the same API for their networks.

### Settings

| Variable | Default | |
|---|---|---|
| `THREADS_AUTOMATION_STATE_DIR` | `~/.local/state/threads-automation` | Browser profiles and the send journal, readable only by you |
| `THREADS_AUTOMATION_DAILY_SENDS` | `40` | Messages an account may send in 24 hours |
| `THREADS_AUTOMATION_TOKEN` | | Secret for `serve` |

The journal keeps a digest of each message, not its text.

### Limits

Checked on the live site with a saved session: finding out who is signed in, listing conversations, reading a conversation page by page, and finding the message field. That inbox held one conversation, with shared posts and no text messages. Text messages, groups, unread conversations and sending were so far checked only in the real browser against an invented page built like the one of Threads.

What was not checked live still needs people with real accounts: [testers wanted](https://github.com/suenot/threads-automation/issues/5).

Text messages of up to 1000 characters in existing conversations. A long message takes about a minute, because it is typed key by key. Attachments are listed by kind; they are not downloaded or sent. Message requests are not listed: accept a request on Threads before answering it. Live chats cannot be answered. The conversation list brings only the newest message of each conversation, so an unread conversation shows 1, however many messages are new.

## Publishing

`threads-publish` publishes one local video and its exact caption from a bound Threads profile through persistent Camoufox. The calling service chooses the account, request ID, input files, Public audience and AI disclosure. It owns scheduling and queueing. Each account has a private persistent profile, device fingerprint, process lock and durable SQLite request journal.

### Bind or refresh a session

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

### Accept the current editor

```sh
uv run --locked threads-publish accept-ui \
  --account caribbeanawesome --video /absolute/path/video.mp4 \
  --metadata-file /absolute/path/metadata.json \
  --privacy public --ai-generated
```

This command uploads a private copy, verifies the complete exact text, playable video preview, Public profile, author and optional AI content badge, and records a private screenshot. It returns `submitted: false`. It never clicks Post. Publication requires a successful acceptance for the saved account, adapter revision and paired runtime. UI changes, missing or ambiguous controls fail before Post.

### Publish from another service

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

### Stable machine result and private data

Every command, including help and parser errors, emits one JSON object on one stdout line. Diagnostics go to stderr. Publish/status/reconcile results contain `platform`, `account`, `request_id`, `status`, `post_url` and `error`; the error is `{code, message}` or `null`.

| Exit | Publication meaning |
| --- | --- |
| 0 | Confirmed or cached `published`. |
| 2 | Invalid input, missing login or wrong account, before Post. |
| 3 | Local/browser/UI failure before Post. |
| 4 | Submission boundary reached; outcome `uncertain`, no retry click. |

`status` returns 0 for any found record and reads without opening media or browser. Account listing and successful login return 0. The default state is `.local/`; override via `--state-dir` or `THREADS_PUBLISH_STATE_DIR`. Keep the entire state directory and journal together when moving or backing up the CLI. Stop all CLI processes before backup.

Profiles, cookie-derived data, journal, upload staging and screenshots are Git-ignored, with private file/directory permissions. Normal logs never contain cookies, full DOM or caption text. Screenshots may contain private information and require manual retention cleanup.

### Verification

```sh
uv run --locked --group dev pytest -q
THREADS_TEST_CAMOUFOX_EXECUTABLE_PATH="$CAMOUFOX_EXECUTABLE_PATH" \
  uv run --locked --group dev pytest -q tests/test_confirmation.py
```

Tests cover one-click journaling, delayed creation responses after composer closure, interrupted submission recovery, argument/media conflicts, profile lock, metadata v1/v2, cookie scope, refresh rollback and unchanged account binding. Controlled paired-browser tests exercise exact target container checks, replies/recommendations supplying misleading caption or video, redirects and AI caption collisions. Live acceptance is separate from controlled tests. This local CLI has no server deployment procedure.

The 2026-10-07 campaign passed live editor acceptance with the exact 260-character metadata text, Public profile, playable master and AI content badge. Its single submission remains `uncertain`: the first confirmation implementation closed Camoufox while the UI still showed Posting, and no exact new post URL was confirmed. That response timing is now fixed and covered by a delayed-response regression. Preserve request `word-quiz-a-miniature-threads-2026-10-07` and its state; reconcile only a verified matching post. Anonymous profile browsing showed a login prompt, so guest visibility has not been verified.

## Development

```sh
uv run --locked --group dev pytest -q
THREADS_AUTOMATION_BROWSER_TESTS=1 uv run --locked --group dev pytest -q tests/test_inbox_browser.py   # messages, in the real browser against an invented page
```

The sign-in window, send journal, HTTP service and command line of `threads-automation` come from [inbox-automation](https://github.com/suenot/inbox-automation), the core shared with the packages of other networks. This repository holds what is specific to Threads: `inbox.py` (the client) and `inbox_parse.py` (the shape of its answers).
