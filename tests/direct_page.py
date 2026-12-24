"""An invented Threads mailbox: its answers in the shape the real page receives, a fake page and a real HTML page that ask for them."""

import json
import time
from urllib.parse import parse_qsl, urlencode

URL = "https://www.threads.com/api/graphql"
UNNAMED = "accepted without a name"  # Threads takes this text and does not name the message
OWNER, ME, ANN, BOB = "63000000001", "17800000000000100", "17800000000000200", "17800000000000300"
LIST, SEND = "BarcelonaMessagesThreadListMailboxQuery", "WmiSlideTextMessageMutation"
READ, TYPING = "WmiSlideThreadMutationsMarkReadMutation", "WmiSlidePublishTypingIndicatorMutation"
IDS = {name: str(9000 + n) for n, name in enumerate((
    LIST, "BarcelonaMessagesThreadListPaginationQuery", "BarcelonaMessageListContainerQuery", "BarcelonaMessageListPaginationQuery"))}
SCRIPT = "\n".join(f'__d("{name}_threadsRelayOperation",[],(function(t,n,r,o,a,i){{a.exports="{number}"}}),null);' for name, number in IDS.items())
USERS = {ME: ("max.owner", "Max Owner"), ANN: ("ann.lee", "Ann Lee"), BOB: ("bob", "")}
GIVEN = "__relay_internal__pv__BarcelonaHasWebFaviconsrelayprovider"
INBOX = {"device_id_for_iris_subscription": "d", "folder": "INBOX", "is_unfiltered": True, GIVEN: True}
VIEWER = {"id": OWNER, "username": "max.owner", "interop_messaging_user_fbid": ME}


def user(member, **extra):
    handle, name = USERS[member]
    return {"__typename": "THMessagingUser", "id": member, "username": handle, "name": name, "reachability_status": "REACHABLE", "blocking": False,
            "restricting": False, "is_unconnected_to_viewer": False, "invite_model_messages_left": None, **extra}


def raw_message(number, at, by=ANN, text="hi", **extra):
    kind = extra.pop("content_type", "TEXT")
    return {"id": f"mid.{number}", "__typename": "SlideMessage", "content_type": kind, "as_micg_interface": {
        "__typename": "TH1To1Message", "id": f"mid.{number}", "message_id": f"mid.{number}", "timestamp_ms": str(at), "sender_fbid": by, "sender": user(by),
        "is_forwarded": False, "msg_edit_history": [], "content": {"__typename": "THMessageTextContent", "text_body": text}, **extra}}


def raw_thread(key, messages, seen=0, **extra):
    """Newest message first, as Threads sends them."""
    newest = sorted(messages, key=lambda m: -int(m["as_micg_interface"]["timestamp_ms"]))
    return {"id": key, "__typename": "SlideThread", "messages": {"edges": [{"node": m, "cursor": "at " + m["id"]} for m in newest]}, "as_micg_interface": {
        "__typename": "THViewer1To1Thread", "id": key, "folder": "INBOX", "thread_type": "ONE_TO_ONE", "is_unread": False,
        "timestamp_ms": newest[0]["as_micg_interface"]["timestamp_ms"] if newest else "0",
        "participants": {"count": 2, "nodes": [user(ME), user(ANN)]}, "read_receipts": [{"participant_fbid": ME, "watermark_timestamp_ms": str(seen)}], **extra}}


class Mailbox:
    """Answers like Threads: 15 conversations with the newest message of each, then ten a page; 20 messages, then as many as asked."""

    def __init__(self, threads):
        self.threads, self.errors = threads, None
        self.asked, self.sent = [], []
        self.lost = False  # an unnamed message does not show up in the conversation

    def answer(self, body: str) -> dict:
        form = dict(parse_qsl(body, keep_blank_values=True))
        name, values = form["fb_api_req_friendly_name"], json.loads(form["variables"])
        self.asked.append((name, values, form))
        if self.errors:
            return {"data": {"x": None}, "errors": self.errors}
        if name == SEND:
            self.sent.append(values)
            text = values["text_body"]["sensitive_string_value"]
            if text == UNNAMED:
                if not self.lost:
                    raw = raw_message(8, int(time.time() * 1000), ME, UNNAMED)
                    self.threads["55555"]["messages"]["edges"].insert(0, {"node": raw, "cursor": "at " + raw["id"]})
                return {"data": {"send_slide_text_message": {}}}
            return {"data": {"send_slide_text_message": {"message_id": "mid.sent", "timestamp_ms": "9000", "id": "mid.sent"}}}
        if name not in IDS:
            return {"data": {}}
        assert form["doc_id"] == IDS[name] and form["fb_dtsg"] == "token"
        settings = [k for k in list(values) if k.startswith("__relay_internal__")]
        assert len(settings) == 4 and values[GIVEN] is True
        found = getattr(self, name)({k: v for k, v in values.items() if k not in settings})
        if found is None:
            return {"data": {}, "errors": [{"code": 1675030, "severity": "CRITICAL", "path": ["get_slide_thread"]}]}
        return {"data": found, "extensions": {"is_final": True}}

    def _page(self, start, size):
        found = sorted(self.threads.values(), key=lambda t: -int(t["as_micg_interface"]["timestamp_ms"]))
        edges = [{"node": t | {"messages": {"edges": t["messages"]["edges"][:1]}}, "cursor": t["id"]} for t in found[start:start + size]]
        return {"id": "mailbox", "threads_by_folder": {"edges": edges, "page_info": {"has_next_page": len(found) > start + size, "end_cursor": str(start + size)}}}

    @staticmethod
    def _messages(thread, start, size):
        edges = thread["messages"]["edges"][start:start + size]
        ahead = len(thread["messages"]["edges"]) > start + size
        return {"edges": edges, "page_info": {"has_next_page": ahead, "end_cursor": edges[-1]["cursor"] if edges else None}}

    def BarcelonaMessagesThreadListMailboxQuery(self, values):
        assert values == {k: v for k, v in INBOX.items() if k != GIVEN}
        return {"get_slide_mailbox_for_iris_subscription": self._page(0, 15)}

    def BarcelonaMessagesThreadListPaginationQuery(self, values):
        assert (values["id"], values["folder"], values["before"], values["last"]) == ("mailbox", "INBOX", None, None)
        return {"fetch__SlideMailbox": self._page(int(values["after"]), values["first"])}

    def BarcelonaMessageListContainerQuery(self, values):
        assert set(values) == {"thread_fbid", "min_uq_seq_id"}
        thread = self.threads.get(values["thread_fbid"])
        return thread and {"get_slide_thread": thread | {"messages": self._messages(thread, 0, 20)}}

    def BarcelonaMessageListPaginationQuery(self, values):
        assert (values["has_live_chats"], values["before"], values["last"]) == (False, None, None)
        thread = self.threads[values["id"]]
        last = next(n for n, e in enumerate(thread["messages"]["edges"]) if e["cursor"] == values["after"])
        return {"fetch__SlideThread": {"messages": self._messages(thread, last + 1, values["first"])}}


FORM = {"av": OWNER, "__a": "1", "fb_dtsg": "token", "fb_api_caller_class": "RelayModern", "fb_api_req_friendly_name": "BarcelonaSomethingElseQuery",
        "variables": "{}", "doc_id": "1"}


class Request:
    method, url = "POST", URL
    post_data = urlencode(FORM)

    async def all_headers(self):
        return {"x-csrftoken": "c", "x-ig-app-id": "1", "x-fb-friendly-name": "BarcelonaSomethingElseQuery", "x-root-field-name": "r",
                "content-type": "application/x-www-form-urlencoded", "cookie": "secret"}


class Response:
    status, url, request = 200, URL, Request()


class Page:
    def __init__(self, mailbox, url="https://www.threads.com/messages"):
        self.mailbox, self.url, self.title, self.status, self.scripts, self.headers = mailbox, url, "t", 200, IDS, None
        self.facts = {"viewer": VIEWER, "inbox": INBOX}

    async def route(self, *_):
        pass

    def on(self, _, listener):
        self.listener = listener

    async def goto(self, *_, **__):
        self.listener(Response())

    async def evaluate(self, script, argument=None):
        if argument is None:
            return self.title
        if argument == LIST:
            return self.facts
        if isinstance(argument[0], str):
            url, self.headers, body, _ = argument
            return [self.status, url, json.dumps(self.mailbox.answer(body)) if self.status == 200 else ""]
        return {n: self.scripts[n] for n in argument[0] if n in self.scripts}


class Context:
    def __init__(self, page):
        self.pages = [page]

    async def cookies(self, _):
        return [{"name": "sessionid", "value": "x"}]


# The page arrives with its list inside, marks an opened conversation as read, tells of the typing and sends what is in its field.
HTML = """<!doctype html><title>Messages</title><script src="/static/messages.js"></script>
<script type="application/json">{"broken": BarcelonaSharedData</script>
<script type="application/json">{"require":[["Loader","load",null,[{"define":[["BarcelonaSharedData",[],__VIEWER__,7]]}]]]}</script>
<script type="application/json">{"require":[["Preloader","add",[],[{"preloaders":[{"queryID":"9000","queryName":"BarcelonaMessagesThreadListMailboxQuery","variables":__INBOX__}]}]]]}</script>
<a role="link" href="/messages/t/55555/"><div>Ann Lee</div><div>hello</div><div>5m</div></a>
<div id="editor" contenteditable="true" role="textbox" data-lexical-editor="true" style="white-space:pre-wrap;min-height:40px"><p><br></p></div><span id="place"></span>
<script>
const FORM = __FORM__, field = document.querySelector('#editor'), place = document.querySelector('#place');
const ask = (name, variables) => fetch('/api/graphql', {method: 'POST', body: new URLSearchParams({...FORM, fb_api_req_friendly_name: name,
  variables: JSON.stringify(variables)}), headers: {'x-fb-friendly-name': name, 'x-csrftoken': 'c'}});
const key = location.pathname.match(/^\\/messages\\/t\\/(\\d+)/);
ask(FORM.fb_api_req_friendly_name, {});
if (key) ask('WmiSlideThreadMutationsMarkReadMutation', {thread: key[1]}).then(r => r.json()).then(() => document.body.dataset.marked = 'yes');
if (key && key[1] === '33333') field.textContent = 'unsent';
if (key && key[1] === '44444') field.remove();
if (key && !sessionStorage.asked) {
  const dialog = document.createElement('div');
  dialog.setAttribute('role', 'dialog'); dialog.style = 'position:fixed;inset:0;background:#fff';
  dialog.innerHTML = '<h2>Turn on notifications</h2><button>Turn on</button><button>Not now</button>';
  dialog.lastChild.onclick = () => { sessionStorage.asked = 1; dialog.remove(); };
  document.body.append(dialog);
}
const send = () => ask('WmiSlideTextMessageMutation', {thread_fbid: key[1], text_body: {sensitive_string_value: field.innerText}}).then(() => field.textContent = '');
field.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } });
field.addEventListener('input', e => {
  ask('WmiSlidePublishTypingIndicatorMutation', {thread_fbid: key[1]});
  place.innerHTML = field.innerText.trim() ? '<div role="button" tabindex="0"><svg role="img" viewBox="0 0 18 18" width="18" height="18"><title>Send</title></svg></div>' : '';
  if (place.firstChild) place.firstChild.onclick = send;
});
</script>""".replace("__FORM__", json.dumps(FORM)).replace("__VIEWER__", json.dumps({"viewer": VIEWER, "device_id": "d"})).replace("__INBOX__", json.dumps(INBOX))
