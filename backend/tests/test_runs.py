import asyncio
import threading
import time

import pytest

from app.runs import Run


@pytest.fixture
def slow(client):
    """Start a slow reply in the background, as from a device that will drop."""
    cid = client.post("/conversations", json={}).json()["id"]
    thread = threading.Thread(
        target=lambda: client.post(f"/conversations/{cid}/chat", json={"message": "answer slowly", "model": "local"})
    )
    thread.start()
    for _ in range(100):
        if any(c["running"] for c in client.get("/conversations").json()):
            break
        time.sleep(0.02)
    yield cid
    thread.join()


def replies(client, cid):
    return [m for m in client.get(f"/conversations/{cid}/messages").json() if m["role"] == "assistant"]


def test_second_device_can_follow_and_replay(client, slow):
    live = client.get(f"/conversations/{slow}/stream").text
    assert "word0 " in live and "word19 " in live and '"done"' in live
    assert client.get(f"/conversations/{slow}/stream").text == live
    assert not client.get("/conversations").json()[0]["running"]


def test_busy_conversation_refuses_changes(client, slow):
    assert client.post(f"/conversations/{slow}/chat", json={"message": "hi"}).status_code == 409
    assert client.patch(f"/conversations/{slow}", json={"local_only": True}).status_code == 409


def test_stop_keeps_the_partial_reply(client, slow):
    time.sleep(0.2)
    assert client.post(f"/conversations/{slow}/stop").status_code == 204
    [reply] = replies(client, slow)
    assert reply["content"].startswith("word0") and "word19" not in reply["content"]
    assert reply["activity"][-1] == {"type": "note", "text": "Stopped."}
    assert '"stopped"' in client.get(f"/conversations/{slow}/stream").text


def test_delete_while_replying(client, slow):
    assert client.delete(f"/conversations/{slow}").status_code == 204
    assert client.get("/conversations").json() == []


def test_reply_survives_a_dropped_connection():
    async def scenario():
        async def source():
            for i in range(5):
                await asyncio.sleep(0.01)
                yield {"n": i}

        run = Run()
        task = asyncio.create_task(run.drive(source()))
        follower = run.follow()
        await anext(follower)
        await follower.aclose()  # the phone locks
        await task
        return [e async for e in run.follow()]

    assert len(asyncio.run(scenario())) == 5


def test_unexpected_failure_is_reported():
    async def scenario():
        async def source():
            raise RuntimeError("secret detail")
            yield

        run = Run()
        await run.drive(source())
        return run.events

    [event] = asyncio.run(scenario())
    assert event["type"] == "error" and "secret" not in event["message"]
