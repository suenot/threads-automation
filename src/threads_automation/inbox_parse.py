"""Threads' message answers as plain dictionaries. No network and no browser here."""

from datetime import datetime, timezone

# Checked in this order: a message type name holds one of these words.
KINDS = (("GIF", "gif"), ("STICKER", "image"), ("IMAGE", "image"), ("VIDEO", "video"), ("AUDIO", "audio"), ("LINK", "shared"), ("XMA", "shared"),
         ("MULTIMEDIA", "other"))
TITLE_LENGTH = 120  # a shared post can be 500 characters long; its beginning is enough to know it


def number(value) -> int:
    """Threads writes times as strings."""
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def iso(milliseconds: int) -> str | None:
    if milliseconds <= 0:
        return None
    return datetime.fromtimestamp(milliseconds / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def flat(node: dict) -> dict:
    """Threads keeps its own fields of a conversation or message in a part shared with Meta's other messengers."""
    return {**node, **(node.get("as_micg_interface") or {})}


def entries(connection) -> list[tuple[str, dict]]:
    """(cursor, node) of one page of a list."""
    return [(e.get("cursor") or "", flat(e["node"])) for e in (connection or {}).get("edges") or [] if (e or {}).get("node")]


def following(connection) -> str | None:
    """Where the list goes on."""
    page = (connection or {}).get("page_info") or {}
    return page.get("end_cursor") if page.get("has_next_page") else None


def person(user: dict) -> dict:
    handle = user.get("username") or ""
    return {"id": str(user.get("id") or ""), "handle": handle, "name": user.get("name") or handle or "Threads"}


def admin(raw: dict) -> bool:
    """A line about the conversation, such as a new name of the group, and not somebody's message."""
    return (raw.get("content") or {}).get("__typename") == "THMessageXMATContent" or "ADMIN" in (raw.get("content_type") or "")


def title_of(card: dict) -> str | None:
    """A shared post has an author and a text, other cards have a title."""
    title = card.get("title_text") or ": ".join(filter(None, (card.get("header_title_text"), card.get("caption_body_text")))) or card.get("target_url")
    title = " ".join((title or "").split())
    return (title if len(title) <= TITLE_LENGTH else title[:TITLE_LENGTH - 1].rstrip() + "…") or None


def text_of(raw: dict) -> str:
    content = raw.get("content") or {}
    written = content.get("text_body") or content.get("xma_text_body") or content.get("threads_post_share_text_body")
    return written or "".join(f.get("plaintext") or "" for f in content.get("text_fragments") or [] if f)


def attachments(raw: dict) -> list[dict]:
    content = raw.get("content") or {}
    found = [{"kind": "forwarded", "name": None}] if raw.get("is_forwarded") else []
    if admin(raw):
        return found
    for name in (content.get("__typename") or "", raw.get("content_type") or ""):
        kind = next((kind for word, kind in KINDS if word in name.upper()), None)
        if kind:
            return [*found, {"kind": kind, "name": title_of(content.get("xma") or content.get("placeholder") or {}) if kind == "shared" else None}]
    # A kind this version does not know, or something that is no longer available.
    return found if text_of(raw) else [*found, {"kind": "other", "name": title_of(content.get("placeholder") or {})}]


def visible(raw: dict) -> bool:
    """Threads marks the lines it keeps to itself; an admin line without words has nothing to show either."""
    return not (raw.get("content") or {}).get("should_hide_for_viewer") and not (admin(raw) and not text_of(raw))


def message(raw: dict, me: str) -> dict:
    sent, sender = number(raw.get("timestamp_ms")), raw.get("sender") or {}
    by = str(raw.get("sender_fbid") or sender.get("id") or "")
    return {"id": f"{sent}.{raw.get('message_id') or raw.get('id') or ''}", "sender": person({**sender, "id": by}), "outgoing": bool(me) and by == me,
            "text": text_of(raw), "subject": None, "created_at": iso(sent), "edited": bool(raw.get("msg_edit_history")), "deleted": False,
            "attachments": attachments(raw)}


def members(thread: dict) -> list[dict]:
    return [flat(p) for p in (thread.get("participants") or {}).get("nodes") or [] if p]


def is_group(thread: dict) -> bool:
    return "Group" in (thread.get("__typename") or "")


def can_reply(thread: dict, me: str) -> bool:
    """The rules by which the page itself shows or hides its message field."""
    if thread.get("folder") in {"PENDING", "SPAM"} or "LiveChat" in (thread.get("__typename") or ""):
        return False
    if is_group(thread):
        return me in {str(p.get("id")) for p in members(thread)}

    def closed(p):
        spent = p.get("is_unconnected_to_viewer") and p.get("invite_model_messages_left") == 0
        return p.get("blocking") or p.get("restricting") or spent or (p.get("reachability_status") or "").startswith("UNREACHABLE")

    return not any(closed(p) for p in members(thread) if str(p.get("id")) != me)


def unread(thread: dict, recent: list[dict], me: str) -> int:
    """Whoever answered has read what came before, also when the answer was sent from here, where reading leaves no mark."""
    if not thread.get("is_unread") or recent and str(recent[0].get("sender_fbid")) == me:
        return 0
    seen = max((number(r.get("watermark_timestamp_ms")) for r in thread.get("read_receipts") or [] if r and str(r.get("participant_fbid")) == me), default=0)
    return max(1, sum(str(m.get("sender_fbid")) != me and number(m.get("timestamp_ms")) > seen for m in recent)) if seen else 1


def conversation(thread: dict, me: str) -> dict:
    recent = [raw for _, raw in entries(thread.get("messages")) if visible(raw) and not admin(raw)]
    everyone = [person(p) for p in members(thread)]
    others = [p for p in everyone if p["id"] != me] or everyone  # a chat with oneself
    return {"id": str(thread.get("id") or ""), "title": thread.get("thread_name") or ", ".join(p["name"] for p in others) or "Threads", "group": is_group(thread),
            "participants": others, "unread": unread(thread, recent, me), "can_reply": can_reply(thread, me),
            "folder": {"PENDING": "requests", "SPAM": "spam"}.get(thread.get("folder"), "inbox"), "updated_at": iso(number(thread.get("timestamp_ms"))),
            "last_message": message(recent[0], me) if recent else None}
