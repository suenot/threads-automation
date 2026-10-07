import asyncio
import os
from pathlib import Path

import pytest
import pytest_asyncio

from threads_automation.browser import ThreadsEditor, browser_session, created_post_urls
from threads_automation.errors import PublishError

PROFILE = "https://www.threads.com/@caribbeanawesome"
POST = PROFILE + "/post/ABC123"
ACCOUNT = {"profile_url": PROFILE, "display_name": "Caribbean Awesome"}
CAPTION = "Exact campaign text.\n\n#WordOrigins"


def result_payload(**changes):
    media = {"user": {"username": "caribbeanawesome"}, "caption": {"text": CAPTION}, "media_type": 2, "code": "ABC123"}
    media.update(changes)
    return {"data": {"media": media}}


def test_causal_result_requires_same_media_author_complete_caption_video_and_code():
    assert created_post_urls(result_payload(), "caribbeanawesome", CAPTION) == {POST}
    for change in ({"user": {"username": "other"}}, {"caption": {"text": CAPTION + " extra"}}, {"media_type": 1}, {"code": "../other"}):
        assert created_post_urls(result_payload(**change), "caribbeanawesome", CAPTION) == set()
    # The matching caption cannot be borrowed from a different response object.
    split = {"media": {"user": {"username": "caribbeanawesome"}, "media_type": 2, "code": "ABC123"}, "reply": {"caption": {"text": CAPTION}}}
    assert created_post_urls(split, "caribbeanawesome", CAPTION) == set()


class Dialog:
    async def wait_for(self, **_):
        pass


class Page:
    def get_by_role(self, *_):
        return Dialog()

    def on(self, *_):
        pass


async def test_unrelated_feed_delta_cannot_confirm_or_save_request_url(tmp_path):
    adapter = ThreadsEditor(object(), {}, tmp_path)
    adapter.page = Page()
    async def forbidden(*_):
        raise AssertionError("Profile delta must not establish causal success")
    adapter.existing_urls = forbidden
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.01):
            await adapter.confirm(set(), ACCOUNT, CAPTION)
    assert adapter.post_url is None


async def test_failed_target_verification_does_not_assign_request_url(tmp_path):
    adapter = ThreadsEditor(object(), {}, tmp_path)
    adapter.page = Page()
    adapter.creation_urls = {POST}
    async def invalid(*_):
        raise PublishError("POST_CAPTION_UNVERIFIED", "Wrong target text", 4)
    adapter.verify_post = invalid
    with pytest.raises(PublishError):
        await adapter.confirm(set(), ACCOUNT, CAPTION)
    assert adapter.post_url is None


async def test_confirmation_waits_for_creation_response_after_composer_closes(tmp_path):
    adapter = ThreadsEditor(object(), {}, tmp_path)
    adapter.page = Page()
    adapter.account = ACCOUNT
    adapter.caption = CAPTION
    class Request:
        method = 'POST'
        post_data = 'fb_api_req_friendly_name=CreateThreadMutation'
    class Response:
        request = Request()
        url = 'https://www.threads.com/api/graphql'
        status = 200
        async def text(self):
            import json
            return json.dumps(result_payload())
    verified = []
    async def verify(url, account, caption):
        verified.append(url)
        return url
    adapter.verify_post = verify
    async def delayed_response():
        await asyncio.sleep(0.02)
        task = asyncio.create_task(adapter.capture_creation(Response()))
        adapter.creation_tasks.append(task)
        await task
    response = asyncio.create_task(delayed_response())
    assert await adapter.confirm(set(), ACCOUNT, CAPTION) == POST
    await response
    assert verified == [POST] and adapter.post_url == POST
    phases = (tmp_path / 'creation-phases.jsonl').read_text()
    assert 'CreateThreadMutation' in phases and POST in phases
    assert 'Exact campaign text' not in phases


async def test_explicit_creation_error_is_redacted_and_does_not_confirm(tmp_path):
    adapter = ThreadsEditor(object(), {}, tmp_path)
    adapter.account = ACCOUNT
    adapter.caption = CAPTION
    class Request:
        method = 'POST'
        post_data = 'fb_api_req_friendly_name=CreateThreadMutation&secret=hidden'
    class Response:
        request = Request()
        url = 'https://www.threads.com/api/graphql?token=hidden'
        status = 400
        async def text(self):
            return '{"errors":[{"code":"MEDIA_REJECTED","message":"private detail"}]}'
    await adapter.capture_creation(Response())
    with pytest.raises(PublishError, match='MEDIA_REJECTED'):
        await adapter.confirm(set(), ACCOUNT, CAPTION)
    assert adapter.post_url is None
    phases = (tmp_path / 'creation-phases.jsonl').read_text()
    assert 'MEDIA_REJECTED' in phases
    assert 'hidden' not in phases and 'private detail' not in phases


async def test_real_adapter_never_repeats_final_click(tmp_path):
    adapter = ThreadsEditor(object(), {}, tmp_path)
    adapter.page = Page()
    class Button:
        clicks = 0
        async def click(self, **_):
            self.clicks += 1
            raise TimeoutError()
    adapter.button = Button()
    with pytest.raises(TimeoutError):
        await adapter.submit()
    with pytest.raises(PublishError):
        await adapter.submit()
    assert adapter.button.clicks == 1


@pytest_asyncio.fixture(scope="module")
async def context(tmp_path_factory):
    executable = os.environ.get("THREADS_TEST_CAMOUFOX_EXECUTABLE_PATH")
    if not executable:
        pytest.skip("Set THREADS_TEST_CAMOUFOX_EXECUTABLE_PATH for controlled browser verification")
    previous = os.environ.get("CAMOUFOX_EXECUTABLE_PATH")
    os.environ["CAMOUFOX_EXECUTABLE_PATH"] = executable
    profile = tmp_path_factory.mktemp("browser") / "profile"
    profile.mkdir()
    try:
        async with browser_session(profile, True) as browser:
            await browser.add_init_script("""for (const [name,value] of Object.entries({duration:38.1,readyState:3,videoWidth:1080,videoHeight:1920})) {
                Object.defineProperty(HTMLVideoElement.prototype,name,{get:()=>value});
            }""")
            yield browser
    finally:
        if previous is None:
            os.environ.pop("CAMOUFOX_EXECUTABLE_PATH", None)
        else:
            os.environ["CAMOUFOX_EXECUTABLE_PATH"] = previous


def article(path="/@caribbeanawesome/post/ABC123", text=CAPTION, video=True):
    import html
    return ('<div data-pressable-container="true"><a href="/@caribbeanawesome">caribbeanawesome</a>'
            f'<a href="{path}">now</a><span dir="auto">{html.escape(text)}</span>'
            + ('<video style="width:100px;height:100px"></video>' if video else '') + '</div>')


async def target(context, markup, redirect=False):
    await context.unroute("https://www.threads.com/**")
    async def handler(route):
        if redirect and route.request.url == POST:
            await route.fulfill(status=302, headers={"location": PROFILE + "/post/OTHER"})
        else:
            await route.fulfill(content_type="text/html", body="<!doctype html><html><body>" + markup + "</body></html>")
    await context.route("https://www.threads.com/**", handler)


@pytest.mark.asyncio(loop_scope="module")
async def test_target_post_accepts_complete_text_and_its_own_video(context, tmp_path):
    await target(context, article())
    adapter = ThreadsEditor(context, {}, tmp_path)
    assert await adapter.verify_post(POST, ACCOUNT, CAPTION) == POST


@pytest.mark.parametrize("own_text,own_video", [("Wrong text", True), (CAPTION + " extra", True), (CAPTION, False)])
@pytest.mark.asyncio(loop_scope="module")
async def test_reply_or_recommendation_cannot_supply_target_caption_or_video(context, tmp_path, own_text, own_video):
    await target(context, article(text=own_text, video=own_video) + article(path="/@caribbeanawesome/post/REPLY"))
    adapter = ThreadsEditor(context, {}, tmp_path)
    with pytest.raises(PublishError):
        await adapter.verify_post(POST, ACCOUNT, CAPTION)


@pytest.mark.asyncio(loop_scope="module")
async def test_target_redirect_is_rejected(context, tmp_path):
    await target(context, article(), redirect=True)
    with pytest.raises(PublishError) as error:
        await ThreadsEditor(context, {}, tmp_path).verify_post(POST, ACCOUNT, CAPTION)
    assert error.value.code == "POST_REDIRECTED"

@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("ai_generated", [False, True])
async def test_caption_cannot_masquerade_as_ai_label(context, tmp_path, monkeypatch, ai_generated):
    import threads_automation.browser as browser
    async def verified(*_):
        pass
    monkeypatch.setattr(browser, "verify_login", verified)
    monkeypatch.setattr(browser, "verify_public", verified)
    badge = '<span>AI content</span>' if ai_generated else ''
    markup = ('<div role="dialog"><span>caribbeanawesome</span>'
              '<div role="textbox" contenteditable="true">AI content</div>' + badge +
              '<video style="width:100px;height:100px"></video><button>Post</button></div>')
    await target(context, markup)
    page = await context.new_page()
    try:
        await page.goto(POST)
        await page.locator('video').evaluate("v=>Object.defineProperty(v,'currentSrc',{get:()=> 'blob:test-video'})")
        adapter = ThreadsEditor(context, {}, tmp_path)
        adapter.page = page
        await adapter.verify(ACCOUNT, "AI content", "public", ai_generated)
        assert adapter.button is not None and not adapter.submitted
    finally:
        await page.close()

@pytest.mark.asyncio(loop_scope="module")
@pytest.mark.parametrize("navigation_handle", ["caribbeanawesome", "other"])
async def test_authenticated_profile_navigation_uses_observed_accessible_name(context, navigation_handle):
    from threads_automation.browser import verify_login
    markup = (f'<a href="/@{navigation_handle}" aria-label="Profile Profile">Profile</a>'
              '<button>Edit profile</button><span>Caribbean Awesome</span>')
    await target(context, markup)
    if navigation_handle == "other":
        with pytest.raises(PublishError) as error:
            await verify_login(context, ACCOUNT)
        assert error.value.code == "ACCOUNT_MISMATCH"
    else:
        await verify_login(context, ACCOUNT)

@pytest.mark.asyncio(loop_scope="module")
async def test_keyboard_preparation_keeps_one_exact_caption(context, tmp_path):
    await target(context, '<div role="dialog"><div role="textbox" contenteditable="true"></div>'
                 '<input type="file"><video style="width:100px;height:100px"></video></div>')
    page = await context.new_page()
    try:
        await page.goto(POST)
        video = tmp_path / "upload.mp4"
        video.write_bytes(b"controlled upload fixture")
        adapter = ThreadsEditor(context, {}, tmp_path / "diagnostics")
        adapter.page = page
        # Model the observed Lexical bug for a bulk insertText input. Native
        # per-character typing remains single; live acceptance checks newlines.
        await page.get_by_role("textbox").evaluate("""e => e.addEventListener('input', event => {
            if (event.inputType === 'insertText' && event.data && event.data.length > 1) e.textContent += event.data;
        })""")
        caption = " ".join(CAPTION.split())
        await adapter.prepare(video, caption, "public", False)
        assert await page.get_by_role("textbox").inner_text() == caption
    finally:
        await page.close()

@pytest.mark.asyncio(loop_scope="module")
async def test_profile_baseline_excludes_threads_logo_and_other_author(context, tmp_path):
    await target(context, '<a href="/" aria-label="Threads">Logo</a><button>Edit profile</button>'
                 '<a href="/@caribbeanawesome" aria-label="Threads">Threads</a>'
                 '<a href="/@caribbeanawesome/post/ABC123">Own post</a>'
                 '<a href="/@other/post/OTHER">Other post</a>')
    adapter = ThreadsEditor(context, {}, tmp_path)
    adapter.account = ACCOUNT
    assert await adapter.existing_urls() == {POST}
