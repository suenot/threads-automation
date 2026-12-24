"""Direct messages against an invented mailbox: reading, refusals and the HTTP answers an inbox application relies on."""

import asyncio
from contextlib import asynccontextmanager
import json

from aiohttp.test_utils import TestClient, TestServer
from inbox_automation import InboxError, service as module
from inbox_automation.service import Service, application
from inbox_automation.state import State
import pytest

from direct_page import ANN, BOB, IDS, INBOX, LIST, ME, OWNER, Context, Mailbox, Page, raw_message, raw_thread, user
from threads_automation import inbox_parse as parse
from threads_automation.inbox import NETWORK, Threads, blocked, main

TOKEN = "t" * 32


def full():
    threads = {str(10000 + n): raw_thread(str(10000 + n), [raw_message(n, 1000 + n)]) for n in range(40)}
    threads["55555"] = raw_thread("55555", [raw_message(100 + n, 5000 + n, ME if n % 2 else ANN, f"text {n}") for n in range(50)])
    return threads


@pytest.fixture
def page():
    return Page(Mailbox(full()))


async def opened(page):
    return await Threads(Context(page), timeout=1).open()


async def code(call):
    with pytest.raises(InboxError) as failure:
        await call
    return failure.value.code


async def test_identity_and_paging_through_conversations(page):
    client = await opened(page)
    assert (client.me, client.handle, client.name) == (OWNER, "max.owner", "max.owner")
    found = await client.conversations(41)
    assert len({c["id"] for c in found}) == 41 and found[0]["id"] == "55555" and found[0]["title"] == "Ann Lee"
    assert [p["id"] for p in found[0]["participants"]] == [ANN]
    assert len(await client.conversations(5)) == 5
    # Cookies stay with the browser; only the headers Threads' page adds are repeated.
    assert page.headers == {"x-csrftoken": "c", "x-ig-app-id": "1", "x-fb-friendly-name": LIST, "content-type": "application/x-www-form-urlencoded"}


async def test_a_page_for_nobody_and_a_page_that_says_nothing(page):
    page.facts = {"viewer": {"id": None, "username": None}, "inbox": INBOX}
    assert await code(opened(page)) == "SIGNED_OUT"
    page.facts = {"viewer": None, "inbox": None}
    assert await code(opened(page)) == "PAGE_CHANGED"


async def test_messages_page_back_without_gaps_or_repeats(page):
    client = await opened(page)
    seen, before = [], None
    while batch := await client.messages("55555", 11, before):
        seen, before = seen + batch, batch[-1]["id"]
    assert [m["text"] for m in seen] == [f"text {n}" for n in reversed(range(50))]
    assert seen[0]["outgoing"] and seen[0]["sender"] == {"id": ME, "handle": "max.owner", "name": "Max Owner"}
    assert not seen[1]["outgoing"] and seen[1]["sender"] == {"id": ANN, "handle": "ann.lee", "name": "Ann Lee"}
    # The list and the history name a message the same way: events depend on it.
    assert seen[0]["id"] == (await client.conversations(1))[0]["last_message"]["id"] == "5049.mid.149"


async def test_older_messages_after_a_restart(page):
    client = await opened(page)
    assert [m["text"] for m in await client.messages("55555", 2, "5010.mid.110")] == ["text 9", "text 8"]


async def test_messages_of_one_moment_are_not_lost_between_pages(page):
    page.mailbox.threads["55555"] = raw_thread("55555", [raw_message(n, 7000, text=str(n)) for n in range(4)])
    client = await opened(page)
    first = await client.messages("55555", 2)
    assert [m["text"] for m in first + await client.messages("55555", 2, first[-1]["id"])] == ["0", "1", "2", "3"]


@pytest.mark.parametrize("status,expected", [(401, "SIGNED_OUT"), (429, "RATE_LIMITED"), (500, "THREADS_ERROR")])
async def test_refusals_are_named(page, status, expected):
    client = await opened(page)
    page.status = status
    assert await code(client.conversations()) == expected


@pytest.mark.parametrize("number,expected", [(1357001, "SIGNED_OUT"), (1675004, "RATE_LIMITED"), (1675030, "THREADS_ERROR")])
async def test_refusals_inside_a_successful_answer(page, number, expected):
    client = await opened(page)
    page.mailbox.errors = [{"code": number, "message": "private words"}]
    with pytest.raises(InboxError) as failure:
        await client.conversations()
    assert failure.value.code == expected and "private" not in failure.value.message


@pytest.mark.parametrize("value", ["", "../messages", "55555/", "1 or 2", None])
async def test_a_conversation_id_cannot_change_the_request(page, value):
    client = await opened(page)
    assert await code(client.messages(value)) == "INVALID_CONVERSATION"


async def test_an_unknown_conversation_and_a_changed_page(page):
    client = await opened(page)
    assert await code(client.messages("77777")) == "CONVERSATION_NOT_FOUND"
    client.ids.pop("BarcelonaMessageListContainerQuery")
    page.scripts = {k: v for k, v in IDS.items() if k != "BarcelonaMessageListContainerQuery"}
    assert await code(client.messages("55555")) == "PAGE_CHANGED"


async def test_nothing_is_entered_where_no_reply_is_possible(page):
    page.mailbox.threads["55555"]["as_micg_interface"]["folder"] = "PENDING"
    client = await opened(page)
    assert await code(client.send("55555", "x", None)) == "CANNOT_REPLY"


def test_pages_that_need_the_owner():
    for path in ("login", "login/", "login/?next=%2Fmessages", "accounts/login/"):
        assert blocked("https://www.threads.com/" + path).code == "SIGNED_OUT"
    for path in ("challenge/", "challenge/v2/x", "checkpoint/", "accounts/suspended/", "auth_platform/", "consent/?flow=x"):
        assert blocked("https://www.threads.com/" + path).code == "CHALLENGE"
    for path in ("messages", "messages/t/55555/", "@login", "settings"):
        assert blocked("https://www.threads.com/" + path) is None


def one(raw):
    return parse.message(parse.flat(raw), ME)


def shown(kind, typename, **content):
    parsed = one(raw_message(1, 1, content_type=kind, content={"__typename": typename, **content}))
    return parsed["text"], parsed["attachments"]


def test_attachments():
    assert shown("IMAGES", "THMessageImagesContent") == ("", [{"kind": "image", "name": None}])
    assert shown("VIDEOS", "THMessageVideosContent", text_body="look") == ("look", [{"kind": "video", "name": None}])
    assert shown("GIFS", "THMessageGifsContent") == ("", [{"kind": "gif", "name": None}])
    assert shown("STICKER", "THMessageStickerContent") == ("", [{"kind": "image", "name": None}])
    # A kind this version does not know, or one that is gone, still says something.
    assert shown("NEW_THING", "THMessageNewThing") == ("", [{"kind": "other", "name": None}])
    assert shown("NEW_THING", "THMessageNewThing", placeholder={"title_text": "Unavailable"}) == ("", [{"kind": "other", "name": "Unavailable"}])


def test_shared_posts_and_cards():
    post = {"title_text": "", "header_title_text": "bob", "caption_body_text": "A post\nof two lines"}
    assert shown("TEXT_POST_APP_LINK_XMA", "THTextPostAppLinkXMA", text_body="", xma=post) == ("", [{"kind": "shared", "name": "bob: A post of two lines"}])
    assert shown("XMA", "THMessageXMAContent", xma_text_body="see", xma={"title_text": "A page"}) == ("see", [{"kind": "shared", "name": "A page"}])
    assert shown("XMA", "THMessageXMAContent", xma={"target_url": "https://example.com/"}) == ("", [{"kind": "shared", "name": "https://example.com/"}])
    long = shown("XMA", "THMessageXMAContent", xma={"title_text": "word " * 100})[1][0]["name"]
    assert len(long) <= 120 and long.endswith("word…")
    assert shown("XMA", "THMessageXMAContent", xma=None) == ("", [{"kind": "shared", "name": None}])


def test_message_variants():
    edited = one(raw_message(1, 1700000000123, msg_edit_history=[{"body": "old"}], is_forwarded=True))
    assert edited["id"] == "1700000000123.mid.1" and edited["created_at"] == "2023-11-14T22:13:20.123Z"
    assert edited["edited"] and edited["attachments"] == [{"kind": "forwarded", "name": None}] and edited["text"] == "hi"
    assert one(raw_message(1, 1, BOB))["sender"] == {"id": BOB, "handle": "bob", "name": "bob"}
    assert one(raw_message(1, 1, BOB, sender=None))["sender"] == {"id": BOB, "handle": "", "name": "Threads"}


async def test_lines_about_the_conversation(page):
    def notice(number, at, *words, **extra):
        return raw_message(number, at, content_type="XMAT", content={"__typename": "THMessageXMATContent", "text_fragments": [{"plaintext": w} for w in words], **extra})

    lines = [raw_message(1, 10), notice(2, 20, "Ann named ", "the group"), notice(3, 30, "secret", should_hide_for_viewer=True), notice(4, 40)]
    page.mailbox.threads["55555"] = raw_thread("55555", lines, is_unread=True)
    client = await opened(page)
    found = await client.messages("55555")
    assert [(m["text"], m["attachments"]) for m in found] == [("Ann named the group", []), ("hi", [])]
    # The list brings one line only. It is nobody's message, so the last message stays unknown.
    listed = next(c for c in await client.conversations(100) if c["id"] == "55555")
    assert listed["last_message"] is None and listed["unread"] == 1


def test_unread_follows_the_read_mark_and_the_last_answer():
    def count(messages, seen, **extra):
        return parse.conversation(parse.flat(raw_thread("1", messages, seen, is_unread=True, **extra)), ME)["unread"]

    three = [raw_message(n, 10 * n) for n in (1, 2, 3)]
    assert parse.conversation(parse.flat(raw_thread("1", three)), ME)["unread"] == 0
    assert count(three, 10) == 2 and count(three, 30) == 1
    assert count(three, 0, read_receipts=[]) == 1
    assert count([*three, raw_message(4, 40, ME)], 10) == 0


def test_conversation_variants():
    def shown(**extra):
        return parse.conversation(parse.flat(raw_thread("1", [raw_message(1, 1)], **extra)), ME)

    def people(*found):
        return {"nodes": list(found)}

    group = {"__typename": "THMessagingViewerGroupThread", "participants": people(user(ME), user(ANN), user(BOB))}
    assert shown(**group)["group"] and shown(**group)["title"] == "Ann Lee, bob" and shown(**group)["can_reply"]
    assert shown(**group, thread_name="Trip")["title"] == "Trip"
    assert not shown(**group | {"participants": people(user(ANN), user(BOB))})["can_reply"]  # no longer in it
    assert not shown(**group | {"__typename": "THViewerGroupLiveChatThread"})["can_reply"]
    assert shown(participants=people(user(ME)))["title"] == "Max Owner"
    assert shown(folder="PENDING")["folder"] == "requests" and shown(folder="SPAM")["folder"] == "spam"
    assert not shown(folder="PENDING")["can_reply"] and not shown(folder="SPAM")["can_reply"]
    for closed in ({"blocking": True}, {"restricting": True}, {"reachability_status": "UNREACHABLE_USER"}, {"is_unconnected_to_viewer": True, "invite_model_messages_left": 0}):
        assert not shown(participants=people(user(ME), user(ANN, **closed)))["can_reply"]
    for open_ in ({"is_unconnected_to_viewer": True, "invite_model_messages_left": 1}, {"reachability_status": "REACHABLE_INVITE_MODEL_TEXT_ONLY"}):
        assert shown(participants=people(user(ME), user(ANN, **open_)))["can_reply"]
    assert parse.conversation(parse.flat(raw_thread("1", [])), ME)["last_message"] is None


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "LOOK_EVERY", 0.01)
    page = Page(Mailbox({"55555": raw_thread("55555", [raw_message(1, 1000)])}))

    @asynccontextmanager
    async def session(profile, headless=True):
        yield Context(page)

    service = Service(NETWORK, State(tmp_path / "state"), session)
    async with TestClient(TestServer(application(service, TOKEN)), headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        client.page = page
        yield client


async def ready(api):
    async with asyncio.timeout(5):
        while True:
            accounts = (await (await api.get("/accounts")).json())["accounts"]
            if accounts and accounts[0]["status"] not in {"signing_in", "starting"}:
                return accounts[0]
            await asyncio.sleep(0.01)


async def test_the_service_signs_in_reads_and_reports_new_messages(api):
    assert (await (await api.post("/accounts")).json())["account"] == "threads-1"
    assert await ready(api) == {"account": "threads-1", "name": "max.owner", "handle": "max.owner", "status": "ready", "error": None}
    path = "/accounts/threads-1/conversations"
    assert (await (await api.get(path)).json())["conversations"][0]["id"] == "55555"
    assert len((await (await api.get(path + "/55555/messages?limit=5")).json())["messages"]) == 1
    cursor = (await (await api.get("/events")).json())["cursor"]
    await asyncio.sleep(0.1)
    api.page.mailbox.threads["55555"] = raw_thread("55555", [raw_message(1, 1000), raw_message(2, 2000, text="one"), raw_message(3, 3000, text="two")])
    api.page.title, found = "changed", []
    async with asyncio.timeout(5):
        while len(found) < 2:
            news = await (await api.get("/events", params={"after": cursor, "wait": 5})).json()
            found, cursor = found + news["events"], news["cursor"]
    assert [e["message"]["text"] for e in found] == ["one", "two"]
    api.page.url = "https://www.threads.com/login/"
    async with asyncio.timeout(5):
        while (await ready(api))["status"] == "ready":
            await asyncio.sleep(0.01)
    assert (await ready(api))["status"] == "signed_out"


def test_the_command_and_its_settings(capsys, tmp_path, monkeypatch):
    assert main(["--state-dir", str(tmp_path / "state"), "accounts"]) == 0
    assert json.loads(capsys.readouterr().out) == {"platform": "threads", "schema": 1, "status": "ok", "error": None, "accounts": []}
    assert main(["--version"]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == NETWORK.version != "0"
    monkeypatch.setenv("THREADS_AUTOMATION_STATE_DIR", str(tmp_path))
    assert (NETWORK.state_root(), NETWORK.setting("TOKEN"), NETWORK.max_text) == (tmp_path, "THREADS_AUTOMATION_TOKEN", 1000)
