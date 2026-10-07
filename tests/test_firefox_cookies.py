from argparse import Namespace
from contextlib import asynccontextmanager
import sqlite3
import time

import pytest

from threads_automation.errors import PublishError
from threads_automation.firefox_cookies import firefox_cookies
from threads_automation.service import login
from threads_automation.state import State


def profile_db(tmp_path, version=17):
    profile = tmp_path / "firefox"
    profile.mkdir()
    db = sqlite3.connect(profile / "cookies.sqlite")
    db.execute(f"PRAGMA user_version={version}")
    db.execute("""CREATE TABLE moz_cookies (
        name TEXT, value TEXT, host TEXT, path TEXT, expiry INTEGER,
        isSecure INTEGER, isHttpOnly INTEGER, sameSite INTEGER, originAttributes TEXT
    )""")
    return profile, db


@pytest.mark.parametrize("version,scale", [(15, 1), (16, 1000), (17, 1000)])
def test_snapshot_preserves_site_host_scope_and_attributes(tmp_path, version, scale):
    profile, db = profile_db(tmp_path, version)
    future = int((time.time() + 86400) * scale)
    rows = [
        ("sessionid", "secret-a", ".threads.com", "/", future, 1, 1, 2, ""),
        ("host-only", "secret-b", "www.threads.net", "/", future, 1, 1, 256, ""),
        ("other", "other-secret", "facebook.com", "/", future, 1, 0, 1, ""),
        ("spoof", "other-secret", "evilthreads.com", "/", future, 1, 0, 1, ""),
        ("container", "secret", ".threads.com", "/", future, 1, 0, 1, "^userContextId=2"),
        ("partition", "secret", ".threads.com", "/", future, 1, 0, 1, "^partitionKey=%28https%2Cexample.com%29"),
        ("missing-scope", "secret", ".threads.com", "/", future, 1, 0, 1, None),
        ("expired", "secret", ".threads.com", "/", 1, 1, 1, 0, ""),
    ]
    db.executemany("INSERT INTO moz_cookies VALUES (?,?,?,?,?,?,?,?,?)", rows)
    db.commit()
    db.close()
    cookies = firefox_cookies(profile)
    assert {cookie["name"] for cookie in cookies} == {"sessionid", "host-only"}
    assert cookies[0] == {"name": "sessionid", "value": "secret-a", "domain": ".threads.com",
                          "path": "/", "expires": future / scale, "secure": True, "httpOnly": True, "sameSite": "Strict"}
    assert cookies[1]["domain"] == "www.threads.net" and "url" not in cookies[1] and "sameSite" not in cookies[1]
    with sqlite3.connect(profile / "cookies.sqlite") as original:
        assert original.execute("SELECT count(*) FROM moz_cookies").fetchone()[0] == len(rows)


def test_unknown_schema_and_missing_session_do_not_expose_values(tmp_path):
    profile, db = profile_db(tmp_path, 18)
    db.close()
    with pytest.raises(PublishError) as error:
        firefox_cookies(profile)
    assert error.value.code == "FIREFOX_SCHEMA_UNSUPPORTED"
    with sqlite3.connect(profile / "cookies.sqlite") as db:
        db.execute("PRAGMA user_version=17")
        db.execute("INSERT INTO moz_cookies VALUES (?,?,?,?,?,?,?,?,?)", (
            "sessionid", "secret", ".threads.com", "/", int((time.time() + 86400) * 1000), 1, 1, 1, "^userContextId=2"))
    with pytest.raises(PublishError) as error:
        firefox_cookies(profile)
    assert error.value.code == "FIREFOX_SESSION_MISSING" and "secret" not in error.value.message
