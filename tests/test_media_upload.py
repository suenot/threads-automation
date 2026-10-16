"""The Post click must wait for Threads' own statement that it holds the file."""

import json

import pytest

from threads_automation.browser import ThreadsEditor
from threads_automation.errors import PublishError

OK = '{"status":"ok","upload_id":"176000000"}'


def response(body=OK, status=200, length="4096", url="https://www.threads.com/rupload_igvideo/fb_uploader_1", method="POST"):
    class Request:
        async def header_value(self, name):
            return length if name == "x-entity-length" else None

    Request.method = method
    class Response:
        request = Request()
        async def text(self):
            return body
    Response.url, Response.status = url, status
    return Response()


def editor(tmp_path, size=4096):
    adapter = ThreadsEditor(object(), {}, tmp_path)
    adapter.expected_size = size
    adapter.upload_timeout = 0.2
    return adapter


def phases(tmp_path):
    return (tmp_path / "creation-phases.jsonl").read_text()


async def test_finished_upload_of_these_bytes_allows_the_post_click(tmp_path):
    adapter = editor(tmp_path)
    await adapter.capture_upload(response())
    await adapter.settle_upload()
    assert adapter.upload_confirmed and adapter.upload_lengths == {4096}
    assert json.loads(phases(tmp_path))["finished"] is True


async def test_segmented_upload_is_complete_when_its_segments_cover_the_file(tmp_path):
    adapter = editor(tmp_path, size=3000)
    await adapter.capture_upload(response(length="1000"))
    await adapter.capture_upload(response(length="2000"))
    await adapter.settle_upload()
    assert adapter.upload_confirmed and adapter.upload_lengths == {1000, 2000}


async def test_unfinished_chunk_is_not_a_finished_upload(tmp_path):
    adapter = editor(tmp_path)
    await adapter.capture_upload(response(body='{"offset":2048}'))
    with pytest.raises(PublishError) as error:
        await adapter.settle_upload()
    assert error.value.code == "MEDIA_UPLOAD_UNCONFIRMED" and not adapter.upload_confirmed
    assert json.loads(phases(tmp_path))["finished"] is False


async def test_rejected_upload_fails_before_submission(tmp_path):
    adapter = editor(tmp_path)
    await adapter.capture_upload(response(body='{"errors":[{"message":"private detail"}]}', status=400,
                                          url="https://www.threads.com/rupload_igvideo/x?token=hidden"))
    with pytest.raises(PublishError) as error:
        await adapter.settle_upload()
    assert error.value.code == "MEDIA_UPLOAD_FAILED" and error.value.exit_code == 3
    assert "hidden" not in phases(tmp_path) and "private detail" not in phases(tmp_path)


async def test_retried_upload_after_a_rejection_still_confirms(tmp_path):
    adapter = editor(tmp_path)
    await adapter.capture_upload(response(body="{}", status=500))
    await adapter.capture_upload(response())
    await adapter.settle_upload()
    assert adapter.upload_confirmed and adapter.upload_error is None


async def test_upload_of_a_different_file_is_refused(tmp_path):
    adapter = editor(tmp_path, size=4096)
    await adapter.capture_upload(response(length="99999"))
    with pytest.raises(PublishError) as error:
        await adapter.settle_upload()
    assert error.value.code == "MEDIA_UPLOAD_MISMATCH" and not adapter.upload_confirmed


@pytest.mark.parametrize("change", [
    {"url": "https://www.threads.com/api/graphql"},
    {"url": "https://www.threads.com/rupload_igphoto/cover_1"},
    {"url": "https://evil.example.com/rupload_igvideo/x"},
    {"method": "GET"}])
async def test_only_this_platform_video_upload_endpoint_can_confirm(tmp_path, change):
    adapter = editor(tmp_path)
    await adapter.capture_upload(response(**change))
    with pytest.raises(PublishError) as error:
        await adapter.settle_upload()
    assert error.value.code == "MEDIA_UPLOAD_UNCONFIRMED"


async def test_an_unreadable_upload_response_never_confirms(tmp_path):
    adapter = editor(tmp_path)
    class Broken:
        url = "https://www.threads.com/rupload_igvideo/x"
        status = 200
        class request:
            method = "POST"
            @staticmethod
            async def header_value(_):
                raise RuntimeError("header unavailable")
    await adapter.capture_upload(Broken())
    with pytest.raises(PublishError):
        await adapter.settle_upload()
