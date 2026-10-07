from argparse import Namespace
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from threads_automation.errors import PublishError
from threads_automation.service import login
from threads_automation.state import State

PROFILE = "https://www.threads.com/@caribbeanawesome"


@pytest.mark.parametrize("mismatch", [False, True])
async def test_refresh_preserves_identity_journal_and_restores_cookies_on_failure(tmp_path, monkeypatch, mismatch):
    import threads_automation.service as service
    state = State(tmp_path / "state")
    state.bind("brand", PROFILE, "Caribbean Awesome")
    state.start("brand", "existing", {}, "hash", {})
    state.finish("brand", "existing", "submitting")
    profile = state.profile("brand")
    (profile / "session-marker").write_text("existing")
    old = [{"name": "sessionid", "value": "old-fixture-value"}]
    imported = [{"name": "sessionid", "value": "imported-fixture-value"}]
    calls = []
    class Context:
        async def cookies(self):
            return old
        async def add_cookies(self, value):
            calls.append(value)
        async def clear_cookies(self):
            calls.append("clear")
    @asynccontextmanager
    async def session(*_):
        yield Context()
    async def verify(*_):
        if mismatch:
            raise PublishError("ACCOUNT_MISMATCH", "Different account")
    monkeypatch.setattr(service, "firefox_cookies", lambda _: imported)
    monkeypatch.setattr(service, "verify_login", verify)
    args = Namespace(account="brand", profile_url=PROFILE, display_name="Caribbean Awesome", import_firefox=tmp_path / "firefox", headless=True, timeout_seconds=30)
    if mismatch:
        with pytest.raises(PublishError):
            await login(state, args, session)
        assert calls == [imported, "clear", old]
    else:
        result, code = await login(state, args, session)
        assert code == 0 and result["status"] == "authenticated" and calls == [imported]
    assert state.account("brand")["profile_url"] == PROFILE
    assert state.get("brand", "existing")["status"] == "submitting"
    assert (profile / "session-marker").read_text() == "existing"
