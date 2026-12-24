"""Direct messages of one signed-in account, through Threads' own web page.

The page arrives with the first conversations and the name of the signed-in account inside it. This client reads from there what
the page asks Threads with, keeps the form of the page's newest request, and asks for conversations and messages from inside the
page. The ids of those queries change with Threads' releases, so they are read from the page's scripts. A message goes through the
page's own composer and one click on Send.
"""

import asyncio
from functools import partial
import json
import re
import time
from urllib.parse import parse_qsl, urlencode, urlparse

from inbox_automation import Client, InboxError, Network, before_time, page_size
from inbox_automation.browser import one
from inbox_automation.cli import main as run
from inbox_automation.client import PAGE, accepted_message
from playwright.async_api import Error as PageError

from . import human
from . import inbox_parse as parse

ORIGIN = "https://www.threads.com"
INBOX = ORIGIN + "/messages"
GRAPHQL = "/api/graphql"
SIGNED_OUT = re.compile(r"^/(login|accounts/(login|logout|onetap|signup))(/|$)")
CHALLENGE = re.compile(r"^/(challenge|checkpoint|auth_platform|consent)(/|$)|^/(accounts/)?(login/two_|suspended|disabled)")
CONVERSATION_ID = re.compile(r"\d{5,40}")

LIST, OLDER = "BarcelonaMessagesThreadListMailboxQuery", "BarcelonaMessagesThreadListPaginationQuery"
THREAD, HISTORY = "BarcelonaMessageListContainerQuery", "BarcelonaMessageListPaginationQuery"
SEND, TYPING = "WmiSlideTextMessageMutation", "WmiSlidePublishTypingIndicatorMutation"
# Opening a conversation tells the other side it was read; reading here must not.
READ_MARKS = re.compile(r"Mark\w*(Read|Seen)\w*Mutation")
# Threads' queries take these from its release settings, and refuse when one is missing. The page names the others itself.
SETTINGS = {f"__relay_internal__pv__{name}relayprovider": False for name in (
    "BarcelonaHasLiveChatCreationWithoutCommunity", "BarcelonaHasLiveChatPinnedTrendCard", "BarcelonaMessagingHasMetaAIBot")}
NOT_SIGNED_IN, SLOW_DOWN, NOT_THERE = {1357001}, {1675004, 1390008}, {1675030}
ANSWER_WITHIN = 20  # seconds for one whole answer
OLDER_CONVERSATIONS = 10  # a page of the list, as the page itself asks

FETCH = """async ([url, headers, body, limit]) => {
  const answer = await fetch(url, {method: 'POST', headers, body, credentials: 'include', signal: AbortSignal.timeout(limit)});
  return [answer.status, answer.url, await answer.text()];
}"""
QUERY_IDS = """async ([names, limit]) => {
  const urls = new Set([...document.querySelectorAll('script[src]')].map(e => e.src));
  for (const e of performance.getEntriesByType('resource')) if (/\\.js(\\?|$)/.test(e.name)) urls.add(e.name);
  const found = {};
  await Promise.all([...urls].filter(u => /cdninstagram|fbcdn|threads\\.(com|net)/.test(u)).map(async u => {
    let text = '';
    try { text = await (await fetch(u, {signal: AbortSignal.timeout(limit)})).text(); } catch { return; }
    for (const name of names) {
      const id = text.match(new RegExp('__d\\\\("' + name + '_threadsRelayOperation",\\\\[\\\\],[^"]*"(\\\\d+)"'));
      if (id) found[name] = id[1];
    }
  }));
  return found;
}"""
# What the page was given by the server: who is signed in, and the exact question behind its list of conversations.
FACTS = """(list) => {
  const found = {};
  const look = value => {
    if (!value || typeof value !== 'object') return;
    if (Array.isArray(value) && value[0] === 'BarcelonaSharedData' && value[2]) found.viewer = value[2].viewer || {};
    if (value.queryName === list && value.variables) found.inbox = value.variables;
    Object.values(value).forEach(look);
  };
  for (const script of document.querySelectorAll('script[type="application/json"]')) {
    if (!/BarcelonaSharedData|"queryName"/.test(script.textContent)) continue;
    try { look(JSON.parse(script.textContent)); } catch {}
  }
  const {id, username, interop_messaging_user_fbid} = found.viewer || {};
  return {viewer: found.viewer && {id, username, interop_messaging_user_fbid}, inbox: found.inbox};
}"""
# What the page shows right now. Threads keeps it current itself, so a change here means "ask again". Ages such as "5m" change alone.
SHOWN = """() => {
  const rows = [...document.querySelectorAll('a[href^="/messages/t/"]')].flatMap(row => row.innerText.split('\\n'));
  return [document.title, ...rows.filter(line => !/^\\W*\\d+\\s?\\p{L}{1,4}\\W*$/u.test(line))].join('|').slice(0, 4000);
}"""
EDITOR = '[contenteditable="true"][data-lexical-editor="true"]'
SEND_BUTTON = re.compile(r"^\s*(Send|Отправить)\s*$")
NOT_NOW = re.compile(r"^\s*(Not now|Не сейчас)\s*$", re.IGNORECASE)


def blocked(url: str) -> InboxError | None:
    path = urlparse(url).path or "/"
    if CHALLENGE.search(path):
        return InboxError("CHALLENGE", "Threads asks for a verification; run login again and pass it in the window.")
    if SIGNED_OUT.search(path):
        return InboxError("SIGNED_OUT", "Threads ended this session; run login again.")
    return None


def conversation_id(value: str) -> str:
    if not isinstance(value, str) or not CONVERSATION_ID.fullmatch(value):
        raise InboxError("INVALID_CONVERSATION", "Take the conversation id from the conversations list.")
    return value


def form_of(request) -> dict:
    """The form of one of the page's own queries, or nothing for any other request."""
    if request.method != "POST" or urlparse(request.url).path.rstrip("/") != GRAPHQL:
        return {}
    try:
        return dict(parse_qsl(request.post_data or "", keep_blank_values=True))
    except Exception:
        return {}  # a file upload is not text


def called(request) -> str:
    return form_of(request).get("fb_api_req_friendly_name", "")


def refused(answer: dict, code: int = 3) -> InboxError | None:
    """Threads reports a refusal inside an answer with status 200."""
    errors = [e for e in answer.get("errors") or [] if isinstance(e, dict)]
    numbers = {parse.number(e.get("code")) for e in errors}
    if numbers & NOT_SIGNED_IN:
        return InboxError("SIGNED_OUT", "Threads ended this session; run login again.")
    if numbers & SLOW_DOWN:
        return InboxError("RATE_LIMITED", "Threads asks to slow down; try again later.", code)
    if any(parse.number(e.get("code")) in NOT_THERE and "get_slide_thread" in (e.get("path") or []) for e in errors):
        return InboxError("CONVERSATION_NOT_FOUND", "Threads knows no such conversation in this account.", code)
    if errors:
        return InboxError("THREADS_ERROR", f"Threads refused the request with code {', '.join(map(str, sorted(numbers)))}.", code)
    return None


def decoded(body: str) -> dict:
    answer = json.loads(body.removeprefix("for (;;);").strip().split("\n", 1)[0])
    if not isinstance(answer, dict):
        raise ValueError("not an answer")
    return answer


class Threads(Client):
    def __init__(self, context, timeout=45):
        self.context, self.timeout = context, timeout
        self.page, self.me, self.handle, self.name = None, None, "", ""
        self.member = ""  # messages know their sender by the messaging id, which is not the account's public id
        self.form, self.headers, self.inbox, self.ids = {}, {}, None, {}
        self._places, self._rehearsing, self._seen, self._tasks = {}, False, asyncio.Event(), set()

    async def open(self):
        """Open the mailbox and learn who is signed in."""
        self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
        await self.page.route(re.compile(re.escape(ORIGIN + GRAPHQL)), self._keep_quiet)
        self.page.on("response", self._watch)
        await self.page.goto(INBOX, wait_until="domcontentloaded", timeout=self.timeout * 1000)
        await self._learned()
        return self

    async def _keep_quiet(self, route):
        name = called(route.request)
        if READ_MARKS.search(name) or self._rehearsing and name == TYPING:
            await route.fulfill(status=200, content_type="application/json", body='{"data":{},"extensions":{"is_final":true}}')
        else:
            await route.fallback()  # not continue_, which would step over whatever else watches this browser's requests

    def _watch(self, response):
        if response.status == 200 and called(response.request):
            task = asyncio.ensure_future(self._learn(response.request))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _learn(self, request):
        """Keep the newest form: the tokens in it grow old."""
        form = form_of(request)
        try:
            headers = await request.all_headers()
        except Exception:
            return  # the page moved on; it will ask again
        self.form = {k: v for k, v in form.items() if k not in {"variables", "doc_id"}}
        self.headers = {k: v for k, v in headers.items() if k in {"accept", "content-type"} or k.startswith("x-") and k != "x-root-field-name"}
        self._seen.set()

    async def _learned(self):
        deadline = time.monotonic() + self.timeout
        while not self.form or self.inbox is None:
            error = blocked(self.page.url)
            if error:
                raise error
            try:
                facts = await self.page.evaluate(FACTS, LIST) if self.inbox is None else {}
            except PageError:
                facts = {}  # the page is on its way to another address
            viewer = facts.get("viewer")
            if viewer is not None and not viewer.get("id"):
                raise blocked(ORIGIN + "/login/")  # the page is there, but for nobody
            if viewer and viewer.get("username") and viewer.get("interop_messaging_user_fbid") and facts.get("inbox"):
                self.me, self.handle, self.name = str(viewer["id"]), viewer["username"], viewer["username"]
                self.member, self.inbox = str(viewer["interop_messaging_user_fbid"]), facts["inbox"]
                continue
            if time.monotonic() > deadline:
                raise InboxError("PAGE_CHANGED", "Threads' messages page did not say who is signed in or what it shows.", 3)
            self._seen.clear()
            try:
                await asyncio.wait_for(self._seen.wait(), 0.5)
            except TimeoutError:
                pass

    async def shown(self) -> str:
        error = blocked(self.page.url)
        if error:
            raise error
        return await self.page.evaluate(SHOWN)

    async def _ask(self, query, **values) -> dict:
        """One of the page's own queries, with the page's own form."""
        await self._learned()
        if query not in self.ids:
            self.ids |= await self.page.evaluate(QUERY_IDS, [[LIST, OLDER, THREAD, HISTORY], ANSWER_WITHIN * 1000])
            if query not in self.ids:
                raise InboxError("PAGE_CHANGED", "Threads changed its message requests; update threads-automation.", 3)
        variables = SETTINGS | {k: v for k, v in self.inbox.items() if k.startswith("__relay_internal__")} | values
        form = self.form | {"fb_api_req_friendly_name": query, "variables": json.dumps(variables, separators=(",", ":")), "doc_id": self.ids[query]}
        status, url, body = await self.page.evaluate(FETCH, [ORIGIN + GRAPHQL, self.headers | {"x-fb-friendly-name": query}, urlencode(form), ANSWER_WITHIN * 1000])
        if status == 429:
            raise InboxError("RATE_LIMITED", "Threads asks to slow down; try again later.", 3)
        if "checkpoint_required" in body[:2000] or "challenge_required" in body[:2000]:
            raise blocked(ORIGIN + "/challenge/")
        if status in {401, 403} or "login_required" in body[:2000]:
            raise blocked(ORIGIN + "/login/")
        if blocked(url):
            raise blocked(url)
        try:
            answer = decoded(body)
        except ValueError:
            raise InboxError("THREADS_ERROR", f"Threads answered with status {status}.", 3) from None
        data = answer.get("data") or {}
        # An answer can hold both what was asked and a complaint about one field of it.
        if not any(data.values()) and refused(answer):
            raise refused(answer)
        return data

    async def conversations(self, limit=PAGE) -> list[dict]:
        limit, found = page_size(limit), {}
        await self._learned()
        mailbox = (await self._ask(LIST, **self.inbox)).get("get_slide_mailbox_for_iris_subscription") or {}
        lasting = mailbox.get("id")
        while True:
            size, page = len(found), mailbox.get("threads_by_folder")
            for _, raw in parse.entries(page):
                item = parse.conversation(raw, self.member)
                if item["id"]:
                    found.setdefault(item["id"], item)
            cursor = parse.following(page)
            if len(found) >= limit or len(found) == size or not cursor or not lasting:
                return sorted(found.values(), key=lambda c: c["updated_at"] or "", reverse=True)[:limit]
            older = await self._ask(OLDER, id=lasting, folder="INBOX", first=OLDER_CONVERSATIONS, after=cursor, before=None, last=None)
            mailbox = older.get("fetch__SlideMailbox") or {}

    async def _thread(self, conversation: str) -> dict:
        thread = (await self._ask(THREAD, thread_fbid=conversation_id(conversation), min_uq_seq_id=None)).get("get_slide_thread")
        if not thread:
            raise InboxError("CONVERSATION_NOT_FOUND", "Threads knows no such conversation in this account.", 3)
        return parse.flat(thread)

    async def _older(self, conversation: str, cursor: str) -> dict:
        data = await self._ask(HISTORY, id=conversation, has_live_chats=False, first=PAGE, after=cursor, before=None, last=None)
        return (data.get("fetch__SlideThread") or {}).get("messages") or {}

    async def messages(self, conversation: str, limit=PAGE, before: str | None = None) -> list[dict]:
        """Newest first."""
        size, moment, found = page_size(limit), before_time(before), []
        # History goes on from a place in it, not from a message, so the place where the last reading ended is kept.
        last, cursor = self._places.get(conversation_id(conversation), (None, None))
        known = before is not None and before == last
        page = await self._older(conversation, cursor) if known else (await self._thread(conversation)).get("messages")
        while True:
            for cursor, raw in parse.entries(page):
                item = parse.message(raw, self.member)
                if parse.visible(raw) and item["id"] != before and parse.number(raw.get("timestamp_ms")) <= moment:
                    found.append((item, cursor))
            ahead = parse.following(page)
            if len(found) >= size or not ahead:
                break
            page = await self._older(conversation, ahead)
            if parse.following(page) == ahead:
                break  # the same place again
        found = found[:size]
        if found and found[-1][1]:
            self._places[conversation] = (found[-1][0]["id"], found[-1][1])
        return [item for item, _ in found]

    async def send(self, conversation: str, text: str, before_send) -> dict | None:
        """Enter the text and click Send once. Without before_send everything but the click is checked."""
        if not parse.can_reply(await self._thread(conversation), self.member):
            raise InboxError("CANNOT_REPLY", "Threads takes no message in this conversation.", 3)
        self._rehearsing = before_send is None  # nobody is about to get a message, so nobody is told of the typing
        await self.page.goto(f"{ORIGIN}/messages/t/{conversation}/", wait_until="domcontentloaded", timeout=self.timeout * 1000)
        editor = self.page.locator(EDITOR)
        try:
            await editor.first.wait_for(state="visible", timeout=self.timeout * 1000)
        except Exception:
            raise blocked(self.page.url) or InboxError("CANNOT_REPLY", "This conversation has no message field.", 3) from None
        await one(editor, "the message field")
        self._same(conversation)
        await self._uncover(editor)
        if await self._typed(editor):
            raise InboxError("DRAFT_PRESENT", "This conversation holds an unsent draft; send or delete it on Threads first.", 3)
        try:
            await human.enter_message(self.page, editor, text)
            await self.page.wait_for_timeout(500)
            if await self._typed(editor) != " ".join(text.split()):
                raise InboxError("TEXT_MISMATCH", "The message field does not hold the requested text.", 3)
            # The button is there only while the field holds something to send.
            button = await one(self.page.get_by_role("button", name=SEND_BUTTON), "the Send button")
            known = {item["id"] for item in await self.messages(conversation)} if before_send else set()
            self._same(conversation)
        except BaseException:
            await self._clear(editor)
            raise
        if before_send is None:
            await self._clear(editor)
            return None
        async with self.page.expect_response(lambda r: called(r.request) == SEND, timeout=self.timeout * 1000) as answer:
            clicked = int(time.time() * 1000)
            before_send()
            await button.click()
        response = await answer.value
        if response.status >= 400:
            raise InboxError("SEND_REJECTED", f"Threads answered the send with status {response.status}; look at the conversation.", 4)
        try:
            payload = decoded((await asyncio.wait_for(response.body(), ANSWER_WITHIN)).decode())
        except Exception:
            payload = {}
        error = refused(payload, 4)
        if error:
            raise error if error.code == "RATE_LIMITED" else InboxError("SEND_REJECTED", f"{error} Look at the conversation.", 4)
        sent = parse.flat((payload.get("data") or {}).get("send_slide_text_message") or {})
        moment, name = parse.number(sent.get("timestamp_ms")), sent.get("message_id")
        if moment and name:
            return {"id": f"{moment}.{name}", "created_at": parse.iso(moment)}
        # Accepted, but in an unknown form: the conversation itself names the message.
        return await accepted_message(self, conversation, text, clicked, known)

    def _same(self, conversation):
        if urlparse(self.page.url).path.rstrip("/") != f"/messages/t/{conversation}":
            raise InboxError("CONVERSATION_NOT_FOUND", "Threads opened another conversation.", 3)

    async def _uncover(self, editor):
        """Threads may offer something in a dialog over the page. Nobody is here to answer, so: not now."""
        for _ in range(2):
            try:
                await editor.click(trial=True, timeout=4000)
                return
            except Exception:
                later = self.page.get_by_role("button", name=NOT_NOW)
                if await later.count() == 1:
                    await later.click()
        raise InboxError("UI_CHANGED", "A dialog covers the message field; run login again and close it in the window.", 3)

    async def _typed(self, editor) -> str:
        return " ".join((await editor.inner_text()).split())

    async def _clear(self, editor):
        try:
            await editor.press("ControlOrMeta+A")
            await editor.press("Backspace")
        except Exception:
            pass


async def signed_in(context) -> bool:
    return any(c["name"] == "sessionid" and c["value"] for c in await context.cookies(ORIGIN))


NETWORK = Network(id="threads", title="Threads", login_url=ORIGIN + "/login/", signed_in=signed_in, client=Threads, port=8798, max_text=1000)
main = partial(run, NETWORK)
