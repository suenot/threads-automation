"""Threads publishing through a persistent, paired Camoufox browser."""
from contextlib import asynccontextmanager
import asyncio
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urljoin, urlsplit
from .errors import PublishError
from .media import probe_video
from .state import private_dir
RUNTIME = {"camoufox": "0.5.7", "playwright": "1.60.0"}
BROWSER_BUILD = "official/156.0.1-beta.34"
HOME = "https://www.threads.com/"
ADAPTER_REVISION = "threads-web-1"
# The composer's preview is local; only the platform's own upload endpoint can
# say that Threads holds these bytes. Video goes to rupload_igvideo, the cover
# frame to rupload_igphoto, and the host differs between the two surfaces.
UPLOAD_HOSTS = {"threads.com", "www.threads.com", "threads.net", "www.threads.net",
                "instagram.com", "www.instagram.com", "i.instagram.com"}
UPLOAD_PATH = re.compile(r"/rupload_igvideo/[^/]{1,200}/?")

def stable_fingerprint(path: Path):
    from camoufox.fingerprints import generate_fingerprint

    try:
        if path.exists():
            value = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(value, dict) or not isinstance(value.get("navigator"), dict) or not isinstance(value.get("screen"), dict):
                raise ValueError()
            return value
        fingerprint = generate_fingerprint(os="macos" if sys.platform == "darwin" else "linux")
        temporary = path.with_suffix(".tmp")
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as stream:
            json.dump(fingerprint, stream)
        os.replace(temporary, path)
        return fingerprint
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise PublishError("FINGERPRINT_INVALID", "Persistent device fingerprint is unreadable; restore its backup instead of silently rotating it.", 3) from exc


@asynccontextmanager
async def browser_session(profile: Path, headless=False):
    from importlib.metadata import version
    from camoufox.async_api import AsyncCamoufox
    from camoufox.multiversion import find_installed_version
    from camoufox.pkgman import launch_path

    if any(version(package) != required for package, required in RUNTIME.items()):
        raise PublishError("RUNTIME_MISMATCH", "Install the pinned Camoufox/Playwright pair with uv sync --locked.", 3)
    override = os.environ.get("CAMOUFOX_EXECUTABLE_PATH", "").strip()
    if override:
        executable = Path(override).expanduser().absolute()
        matching = False
        for parent in list(executable.parents)[:4]:
            metadata = parent / "version.json"
            if metadata.is_file():
                try:
                    build = json.loads(metadata.read_text())
                    matching = build["version"] == "156.0.1" and build["build"] == "beta.34"
                except (OSError, ValueError, KeyError, TypeError):
                    pass
                break
        if not executable.is_file() or not matching:
            raise PublishError("BROWSER_MISMATCH", "Explicit Camoufox executable needs matching 156.0.1-beta.34 version.json metadata.", 3)
    else:
        installed = find_installed_version(BROWSER_BUILD)
        if not installed:
            raise PublishError("BROWSER_MISSING", "Install paired official/156.0.1-beta.34 with python -m camoufox fetch before publishing.", 3)
        executable = Path(launch_path(installed))
    fingerprint = stable_fingerprint(profile.parent / "fingerprint.json")
    mode = "virtual" if headless and sys.platform.startswith("linux") else headless
    try:
        async with AsyncCamoufox(persistent_context=True, user_data_dir=str(profile), executable_path=str(executable), fingerprint=fingerprint,
                                headless=mode, humanize=1.0, locale="en-US", block_images=False) as context:
            context.set_default_timeout(30000)
            yield context
    finally:
        for directory, _, files in os.walk(profile):
            Path(directory).chmod(0o700)
            for name in files:
                path = Path(directory) / name
                if not path.is_symlink():
                    path.chmod(0o600)


async def one(locator, description):
    count = await locator.count()
    if count != 1:
        raise PublishError("UI_CHANGED", f"Cannot uniquely locate {description}; found {count} controls.", 3)
    return locator



def accepted_contract(account):
    try:
        saved = json.loads(account["ui_contract"])
        if saved["adapter_revision"] != ADAPTER_REVISION or saved["runtime"] != RUNTIME or not saved["evidence_sha256"]:
            raise ValueError()
        return saved["contract"]
    except (ValueError, KeyError, TypeError):
        raise PublishError("UI_NOT_VERIFIED", "Run accept-ui with this account and paired browser before publishing.", 3) from None


def post_url(value):
    parsed = urlsplit(urljoin(HOME, value))
    if (parsed.scheme != "https" or parsed.netloc.lower() not in {"threads.com", "www.threads.com", "threads.net", "www.threads.net"}
            or not re.fullmatch(r"/@[A-Za-z0-9._]+/post/[A-Za-z0-9_-]+/?", parsed.path) or parsed.fragment):
        raise PublishError("INVALID_POST_URL", "Use a concrete HTTPS Threads /@handle/post/ID URL.")
    return HOME.rstrip("/") + parsed.path.rstrip("/")


async def verify_login(context, expected):
    """The own Profile navigation and Edit profile control must both agree."""
    from .state import profile_url
    page = await context.new_page()
    try:
        await page.goto(HOME, wait_until="domcontentloaded")
        navigation = page.get_by_role("link", name=re.compile(r"^Profile(?: Profile)?$"))
        try:
            await navigation.wait_for(state="visible", timeout=30000)
        except Exception:
            raise PublishError("LOGIN_REQUIRED", "Authenticated Threads Profile navigation is unavailable.") from None
        navigation = await one(navigation, "authenticated Profile navigation")
        actual = profile_url(urljoin(HOME, await navigation.get_attribute("href") or ""))
        if actual != expected["profile_url"]:
            raise PublishError("ACCOUNT_MISMATCH", "Threads authenticated Profile navigation differs from the requested account.")
        await page.goto(expected["profile_url"], wait_until="domcontentloaded")
        await page.get_by_role("button", name="Edit profile", exact=True).wait_for(state="visible")
        owner = await one(page.get_by_role("button", name="Edit profile", exact=True), "owned profile Edit profile control")
        await owner.wait_for(state="visible")
        display = await one(page.get_by_text(expected["display_name"], exact=True), "expected profile display name")
        await display.wait_for(state="visible")
    finally:
        await page.close()


async def verify_public(context):
    page = await context.new_page()
    try:
        await page.goto(HOME + "settings/privacy", wait_until="domcontentloaded")
        row = page.locator('a[href="/settings/v2/profile_privacy/"]')
        await row.wait_for(state="visible", timeout=30000)
        row = await one(row, "profile privacy setting")
        if " ".join((await row.inner_text()).split()) != "Private profile Public":
            raise PublishError("PUBLIC_ACCOUNT_REQUIRED", "Threads profile privacy must read Public before Post.", 3)
    finally:
        await page.close()


class ThreadsEditor:
    def __init__(self, context, contract, diagnostics):
        self.context = context
        self.diagnostics = private_dir(diagnostics)
        self.page = None
        self.account = None
        self.post_url = None
        self.button = None
        self.submitted = False
        self.creation_tasks = []
        self.creation_urls = set()
        self.creation_ready = asyncio.Event()
        self.creation_error = None
        self.caption = None
        self.observed = 0
        self.expected_media = None
        self.expected_size = None
        self.upload_tasks = []
        self.upload_lengths = set()
        self.upload_ready = asyncio.Event()
        self.upload_error = None
        self.upload_confirmed = False
        self.upload_timeout = 180

    def record_creation_phase(self, summary):
        path = self.diagnostics / "creation-phases.jsonl"
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as stream:
            stream.write(json.dumps(summary, sort_keys=True) + "\n")

    async def screenshot(self, name="last-failure.png"):
        if self.page and not self.page.is_closed():
            path = self.diagnostics / name
            try:
                await self.page.screenshot(path=str(path), timeout=5000)
                path.chmod(0o600)
                return path
            except Exception:
                pass
        return None

    async def existing_urls(self):
        page = await self.context.new_page()
        try:
            await page.goto(self.account["profile_url"], wait_until="domcontentloaded")
            await page.get_by_role("button", name="Edit profile", exact=True).wait_for(state="visible")
            await page.locator('a[aria-label="Threads"][href="' + urlsplit(self.account["profile_url"]).path + '"]').wait_for(state="visible")
            # Wait for the profile feed to finish rendering, including an empty account.
            await page.wait_for_timeout(2000)
            raw = await page.locator('a[href*="/post/"]').evaluate_all("es => es.map(e => e.href)")
            return {post_url(url) for url in raw if urlsplit(url).path.startswith(urlsplit(self.account["profile_url"]).path + "/post/")}
        finally:
            await page.close()

    async def open_editor(self, account):
        await verify_login(self.context, account)
        await verify_public(self.context)
        self.account = account
        self.page = await self.context.new_page()
        await self.page.goto(account["profile_url"], wait_until="domcontentloaded")
        create = self.page.get_by_role("button", name="New thread", exact=True)
        await create.wait_for(state="visible")
        await (await one(create, "New thread navigation")).click()
        await self.page.get_by_role("dialog").wait_for(state="visible")

    async def dialog(self):
        return await one(self.page.get_by_role("dialog").filter(visible=True), "Threads composer")

    async def prepare(self, video, caption, privacy, ai_generated):
        self.expected_media = probe_video(Path(video))
        self.expected_size = Path(video).stat().st_size
        dialog = await self.dialog()
        editor = await one(dialog.get_by_role("textbox"), "post text editor")
        # Threads' Lexical editor duplicates Playwright fill/insertText in the
        # observed Camoufox runtime. Native key events insert the text once.
        if (await editor.inner_text()).strip():
            raise PublishError("EDITOR_NOT_EMPTY", "New Threads composer already contains text; inspect its draft before uploading.", 3)
        await editor.focus()
        await editor.press("Meta+A" if sys.platform == "darwin" else "Control+A")
        await editor.press("Backspace")
        await self.page.keyboard.type(caption, delay=0)
        self.caption = caption
        # Watch the upload before the file is handed over, so the finished
        # upload for this request can be required before the Post click.
        self.page.on("response", lambda response: self.upload_tasks.append(asyncio.create_task(self.capture_upload(response))))
        upload = await one(dialog.locator('input[type="file"]'), "media file input")
        await upload.set_input_files(str(video))
        await dialog.locator("video").wait_for(state="visible", timeout=120000)
        if ai_generated:
            await (await one(dialog.get_by_role("button", name="More", exact=True), "composer More menu")).click()
            label = self.page.get_by_role("menuitem", name="Add AI label", exact=True)
            await (await one(label, "Add AI label menu item")).click()
        await self.page.wait_for_function("""() => {
            const v = document.querySelector('[role=dialog] video');
            return v && v.readyState >= 2 && v.videoWidth > 0 && v.duration > 0;
        }""", timeout=120000)
        await self.settle_upload()

    async def verify(self, account, caption, privacy, ai_generated):
        await verify_login(self.context, account)
        await verify_public(self.context)
        dialog = await self.dialog()
        handle = urlsplit(account["profile_url"]).path.lstrip("/@")
        author = await one(dialog.get_by_text(handle, exact=True).locator("xpath=self::*[not(ancestor-or-self::*[@role='textbox'])]"), "composer author")
        await author.wait_for(state="visible")
        editor = await one(dialog.get_by_role("textbox"), "post text editor")
        actual = await editor.inner_text()
        if actual != caption:
            raise PublishError("CAPTION_MISMATCH", "Threads composer differs from the exact requested text.", 3)
        video = await one(dialog.locator("video"), "single attached video preview")
        await video.wait_for(state="visible")
        media = await video.evaluate("v=>({duration:v.duration,width:v.videoWidth,height:v.videoHeight,src:v.currentSrc})")
        if not media["duration"] > 0 or not media["width"] > 0 or not media["height"] > 0 or not media["src"].startswith("blob:"):
            raise PublishError("MEDIA_NOT_READY", "A playable local video preview was not confirmed.", 3)
        # "A playable video" is not the same as "the requested video". On
        # 15 October 2026 the composer presented the previous campaign's
        # 41.7-second Key West film while this campaign's text stood above it,
        # and every check here passed, because none of them looked at which
        # video it was. The attached preview must match the probed file.
        expected = self.expected_media
        if not expected:
            raise PublishError("MEDIA_NOT_PROBED", "The requested video was not probed before verification; prepare must run first.", 3)
        if abs(media["duration"] - expected["duration"]) > 0.3:
            raise PublishError("MEDIA_MISMATCH",
                               f"Composer holds a {media['duration']:.2f}s video; the requested file is {expected['duration']:.2f}s.", 3)
        if (media["width"], media["height"]) != (expected["width"], expected["height"]):
            raise PublishError("MEDIA_MISMATCH",
                               f"Composer holds a {media['width']}x{media['height']} video; the requested file is {expected['width']}x{expected['height']}.", 3)
        ai_marker = dialog.get_by_text("AI content", exact=True).locator("xpath=self::*[not(ancestor-or-self::*[@role='textbox'])]")
        if ai_generated:
            await (await one(ai_marker, "enabled AI content marker")).wait_for(state="visible")
        elif await ai_marker.count():
            raise PublishError("AI_LABEL_MISMATCH", "Composer has an unexpected AI content label.", 3)
        if not self.upload_confirmed:
            raise PublishError("MEDIA_UPLOAD_UNCONFIRMED", "No finished Threads media upload was observed for this request; Post is not allowed yet.", 3)
        self.button = await one(dialog.get_by_role("button", name="Post", exact=True), "final Post button")
        if await self.button.get_attribute("aria-disabled") == "true" or not await self.button.is_enabled():
            raise PublishError("POST_DISABLED", "Threads Post control is disabled.", 3)
        await self.button.click(trial=True)

    async def capture_upload(self, response):
        """Record the media upload's own result; a preview is not an upload."""
        try:
            endpoint = urlsplit(response.url)
            if (response.request.method != "POST" or endpoint.hostname not in UPLOAD_HOSTS
                    or not UPLOAD_PATH.fullmatch(endpoint.path)):
                return
            length = await response.request.header_value("x-entity-length")
            summary = {"phase": "upload", "status": response.status,
                       "entity_length": int(length) if length and length.isdigit() else None}
            try:
                payload = json.loads((await response.text()).removeprefix("for (;;);"))
            except Exception:
                payload, summary["parse_failed"] = None, True
            # An intermediate chunk answers with its offset. Only the final
            # response carries the upload identity Threads will configure.
            finished = (response.status == 200 and isinstance(payload, dict)
                        and (payload.get("status") == "ok" or isinstance(payload.get("upload_id"), str)))
            summary["finished"] = finished
            if finished:
                self.upload_error = None
                if summary["entity_length"]:
                    self.upload_lengths.add(summary["entity_length"])
                self.upload_ready.set()
            elif response.status >= 400:
                self.upload_error = f"HTTP_{response.status}"
                self.upload_ready.set()
            try:
                self.record_creation_phase(summary)
            except OSError:
                pass
        except Exception:
            # A lost observation must never be read as a finished upload.
            return

    async def settle_upload(self):
        """Block until Threads has accepted this request's media, or refuse."""
        try:
            async with asyncio.timeout(self.upload_timeout):
                await self.upload_ready.wait()
        except TimeoutError:
            raise PublishError("MEDIA_UPLOAD_UNCONFIRMED",
                               "Threads never reported a finished media upload for this request; the composer preview does not prove the video reached the platform.", 3) from None
        if self.upload_error:
            raise PublishError("MEDIA_UPLOAD_FAILED", f"Threads rejected this request's media upload ({self.upload_error}).", 3)
        # A segmented upload reports one length per segment, a single-request
        # upload the whole file. Neither may describe a different file.
        if self.upload_lengths and self.expected_size not in {sum(self.upload_lengths), *self.upload_lengths}:
            raise PublishError("MEDIA_UPLOAD_MISMATCH",
                               f"The finished upload carried {sorted(self.upload_lengths)} bytes; this request's file is {self.expected_size} bytes.", 3)
        self.upload_confirmed = True

    async def capture_creation(self, response):
        """Record safe mutation phases and read only causal creation results."""
        try:
            request = response.request
            endpoint = urlsplit(response.url)
            if request.method != "POST" or endpoint.hostname not in {"www.threads.com", "threads.com"}:
                return
            form = parse_qs(request.post_data or "")
            operation = form.get("fb_api_req_friendly_name", [""])[0]
            operation = operation or (await request.header_value("x-fb-friendly-name") or "")
            mutation = bool(re.search(r"(?:Create|Publish|Configure).*?(?:Thread|Post|Media)", operation, re.I))
            api_creation = bool(re.fullmatch(r"/api/v1/media/configure(?:_to_thread)?/?", endpoint.path))
            named = operation if re.fullmatch(r"[A-Za-z0-9_]{1,100}", operation) else "unknown"
            if not (mutation or api_creation):
                # The 16 October publish produced no creation response under
                # these two patterns, so the endpoint that creates a post is
                # not yet known. Record the shape of post-click traffic —
                # path, status and operation name, never a body — so the next
                # run names it instead of leaving the request uncertain again.
                if self.submitted and self.observed < 40 and (endpoint.path.startswith("/api/") or "graphql" in endpoint.path):
                    self.observed += 1
                    try:
                        self.record_creation_phase({"phase": "post-click", "path": endpoint.path,
                                                    "status": response.status, "operation": named})
                    except OSError:
                        pass
                return
            summary = {"path": endpoint.path, "status": response.status, "operation": named}
            try:
                raw = await response.text()
                payload = json.loads(raw.removeprefix("for (;;);"))
                if isinstance(payload, dict):
                    handle = urlsplit(self.account["profile_url"]).path.lstrip("/@")
                    urls = created_post_urls(payload, handle, self.caption) if response.status == 200 else set()
                    self.creation_urls.update(urls)
                    summary["post_urls"] = sorted(urls)
                    errors = payload.get("errors") or payload.get("error")
                    if isinstance(errors, list):
                        errors = errors[0] if errors else None
                    if isinstance(errors, dict):
                        code = errors.get("code", errors.get("error_code"))
                        summary["error_code"] = str(code) if isinstance(code, int) or (isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_]{1,80}", code)) else "unknown"
                        self.creation_error = summary["error_code"]
                    elif response.status >= 400:
                        self.creation_error = f"HTTP_{response.status}"
                else:
                    summary["result_shape"] = type(payload).__name__
            except Exception:
                summary["parse_failed"] = True
            finally:
                try:
                    self.record_creation_phase(summary)
                except OSError:
                    pass
                if self.creation_urls or self.creation_error:
                    self.creation_ready.set()
        except Exception:
            # Missing diagnostics cannot establish success or trigger another Post.
            return

    async def submit(self):
        if self.submitted or self.button is None:
            raise PublishError("ALREADY_SUBMITTED", "Refusing another Post click.", 4)
        self.submitted = True
        self.page.on("response", lambda response: self.creation_tasks.append(asyncio.create_task(self.capture_creation(response))))
        # Playwright performs only this single action. A lost response is uncertain.
        await self.button.click(timeout=30000, no_wait_after=True)

    async def verify_post(self, url, account, caption):
        url = post_url(url)
        if not urlsplit(url).path.startswith(urlsplit(account["profile_url"]).path + "/post/"):
            raise PublishError("ACCOUNT_MISMATCH", "Concrete Threads post URL names another author.", 4)
        page = await self.context.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded")
            try:
                actual = post_url(page.url)
            except PublishError:
                actual = None
            if actual != url:
                raise PublishError("POST_REDIRECTED", "Threads did not retain the exact target post URL.", 4)
            path = urlsplit(url).path
            permalink = page.locator('a[href="' + path + '"]:not([aria-label="Column title"])').filter(visible=True)
            await permalink.first.wait_for(state="visible", timeout=30000)
            container = permalink.locator("xpath=ancestor::*[@data-pressable-container='true'][1]")
            # Threads renders the permalink before the post container it sits
            # in, so the ancestor must be waited for rather than counted at once.
            await container.first.wait_for(state="visible", timeout=30000)
            container = await one(container, "exact target post container")
            handle = urlsplit(account["profile_url"]).path.lstrip("/@")
            author = await one(container.get_by_role("link", name=handle, exact=True), "target post author")
            if urljoin(HOME, await author.get_attribute("href") or "").rstrip("/") != account["profile_url"]:
                raise PublishError("POST_AUTHOR_UNVERIFIED", "Target post author link was not confirmed.", 4)
            spans = container.locator('span[dir="auto"]').locator("xpath=self::*[not(ancestor::a) and not(ancestor::*[@role='button'])]")
            texts = [" ".join(text.split()) for text in await spans.all_inner_texts()]
            # The composer takes one block of text, but the published post
            # renders each paragraph as its own span, between the timestamp and
            # the reply controls. The request's paragraphs must therefore appear
            # in order, unbroken and exactly once, rather than in a single span.
            wanted = [" ".join(part.split()) for part in caption.split("\n") if part.strip()]
            if wanted:
                runs = sum(texts[index:index + len(wanted)] == wanted for index in range(len(texts) - len(wanted) + 1))
                if runs != 1:
                    raise PublishError("POST_CAPTION_UNVERIFIED", "The target post does not have the complete exact normalized caption.", 4)
            elif any(texts):
                raise PublishError("POST_CAPTION_UNVERIFIED", "The target post carries text although none was requested.", 4)
            video = await one(container.locator("video").filter(visible=True), "target post video")
            # The feed remounts the player while it loads, so an element that
            # answered once can answer NaN a moment later. Read it until the
            # metadata is actually there instead of trusting a single reply.
            media = None
            for _ in range(15):
                try:
                    media = await video.evaluate("v=>({duration:v.duration,width:v.videoWidth,height:v.videoHeight})")
                except Exception:
                    media = None
                if media and media["duration"] > 0 and min(media["width"], media["height"]) > 0:
                    break
                await page.wait_for_timeout(2000)
            if not media or not media["duration"] > 0 or min(media["width"], media["height"]) <= 0:
                raise PublishError("POST_MEDIA_UNVERIFIED", "Target post video metadata was not confirmed.", 4)
            # The 15 October substitution was visible only here: the published
            # post carried the previous campaign's film under this text. Threads
            # re-encodes, so compare what a re-encode keeps — length and shape.
            expected = self.expected_media
            if not expected:
                raise PublishError("POST_MEDIA_UNVERIFIED", "The requested video was not probed, so the published post's media cannot be compared.", 4)
            drift = max(0.75, expected["duration"] * 0.02)
            if abs(media["duration"] - expected["duration"]) > drift:
                raise PublishError("POST_MEDIA_MISMATCH",
                                   f"The published post holds a {media['duration']:.2f}s video; this request's file is {expected['duration']:.2f}s.", 4)
            if abs(media["width"] / media["height"] - expected["width"] / expected["height"]) > 0.02:
                raise PublishError("POST_MEDIA_MISMATCH",
                                   f"The published post holds a {media['width']}x{media['height']} video; this request's file is {expected['width']}x{expected['height']}.", 4)
            return url
        finally:
            await page.close()

    async def confirm(self, before, account, caption):
        # Video processing can continue after the composer closes. Keep the
        # browser alive until the command's configured deadline; never click again.
        if not self.creation_urls:
            await self.creation_ready.wait()
        if self.creation_error and not self.creation_urls:
            raise PublishError("POSTING_ERROR", f"Threads returned a posting error ({self.creation_error}); inspect this request before reconciliation.", 4)
        if self.creation_tasks:
            await asyncio.gather(*self.creation_tasks, return_exceptions=True)
        if len(self.creation_urls) != 1:
            raise PublishError("CREATION_UNVERIFIED", "No unique author/text/post URL in the causal creation response; inspect and reconcile this request manually.", 4)
        url = next(iter(self.creation_urls))
        if url in before:
            raise PublishError("POST_ALREADY_EXISTED", "Creation response names a post present before submission.", 4)
        verified = await self.verify_post(url, account, caption)
        self.post_url = verified
        return verified


def created_post_urls(payload, handle, caption):
    """A creation result must carry media code, matching author and exact text together."""
    found = set()
    def visit(value):
        if isinstance(value, dict):
            user = value.get("user", {})
            text = value.get("caption", {})
            code = value.get("code", value.get("shortcode"))
            if (isinstance(user, dict) and user.get("username") == handle and isinstance(text, dict)
                    and text.get("text") == caption and isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_-]+", code)
                    and value.get("media_type") == 2):
                found.add(HOME + "@" + handle + "/post/" + code)
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
    visit(payload)
    return found
