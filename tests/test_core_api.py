"""HTTP API against a live uvicorn server (mock engine, temp home)."""

from __future__ import annotations

import asyncio
import json
import sys
import types

import httpx
import pytest
import uvicorn
from core_fixtures import STORYBOARD

from solostudio.api.app import create_app
from solostudio.pipeline import Studio


@pytest.fixture
async def server(settings):
    studio = Studio(settings)
    app = create_app(settings, studio, health=False)
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on")
    srv = uvicorn.Server(config)
    task = asyncio.create_task(srv.serve())
    for _ in range(200):
        if srv.started:
            break
        await asyncio.sleep(0.02)
    port = srv.servers[0].sockets[0].getsockname()[1]
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
        client.studio = studio  # type: ignore[attr-defined]
        client.app = app  # type: ignore[attr-defined]
        yield client
    srv.should_exit = True
    await task


class SSE:
    """Reads one SSE response through a single line iterator (abandoning an
    `aiter_lines()` iterator closes the stream when it is garbage collected)."""

    def __init__(self, response: httpx.Response) -> None:
        self.lines = response.aiter_lines()
        self.events: list[tuple[str, dict]] = []
        self._event: str | None = None

    async def until(self, cond, limit: float = 20) -> list[tuple[str, dict]]:
        async def run():
            async for line in self.lines:
                if line.startswith("event: "):
                    self._event = line[7:]
                elif line.startswith("data: "):
                    self.events.append((self._event, json.loads(line[6:])))
                    if cond(self.events):
                        return

        await asyncio.wait_for(run(), limit)
        return self.events

    async def rest(self) -> list[str]:
        return [line async for line in self.lines]


async def create(client, **body) -> str:
    r = await client.post("/api/projects", json={"title": "Night Swim", **body})
    assert r.status_code == 200, r.text
    return r.json()["film"]["id"]


async def wait_jobs(client, timeout=60):
    await client.studio.jobs.wait_idle(timeout)


async def test_projects_ops_undo_yaml(server):
    r = await server.get("/")
    assert r.status_code == 200
    r = await server.get("/api/nope")
    assert r.status_code == 404 and "error" in r.json()

    pid = await create(server, idea="A swim at night", aspect="1:1")
    r = await server.get("/api/projects")
    assert [p["id"] for p in r.json()] == [pid]
    r = await server.post(f"/api/projects/{pid}/ops", json={"op": "write_storyboard", "args": STORYBOARD})
    body = r.json()
    assert r.status_code == 200 and body["summary"].startswith("Storyboard written")
    assert len(body["data"]["shot_ids"]) == 3 and body["view"]["can_undo"]
    assert body["view"]["timeline"]["width"] == 640

    r = await server.post(f"/api/projects/{pid}/ops", json={"op": "update_shot", "args": {"id": "zzz"}})
    assert r.status_code == 400 and "No shot" in r.json()["error"]
    r = await server.post(f"/api/projects/{pid}/ops", json={"args": {}})
    assert r.status_code == 400 and "op" in r.json()["error"]
    r = await server.get("/api/projects/nope-0000")
    assert r.status_code == 404

    r = await server.post(f"/api/projects/{pid}/undo")
    assert r.json()["film"]["storyboard"]["shots"] == []
    r = await server.post(f"/api/projects/{pid}/redo")
    assert len(r.json()["film"]["storyboard"]["shots"]) == 3

    r = await server.get(f"/api/projects/{pid}/film.yaml")
    assert r.headers["content-type"].startswith("text/yaml")
    text = r.text.replace("title: Night Swim", "title: Edited")
    r = await server.put(f"/api/projects/{pid}/film.yaml", content=text.encode())
    assert r.status_code == 200 and r.json()["film"]["title"] == "Edited"
    r = await server.put(f"/api/projects/{pid}/film.yaml", content=b"title: [oops")
    assert r.status_code == 400 and "YAML" in r.json()["error"]

    r = await server.post(f"/api/projects/{pid}/duplicate")
    dup = r.json()["film"]["id"]
    r = await server.delete(f"/api/projects/{dup}")
    assert r.json() == {"ok": True}
    assert [p["id"] for p in (await server.get("/api/projects")).json()] == [pid]


async def test_generate_files_peaks_titles_export(server):
    pid = await create(server)
    await server.post(f"/api/projects/{pid}/ops", json={"op": "write_storyboard", "args": STORYBOARD})
    r = await server.post(f"/api/projects/{pid}/generate", json={"kind": "stills"})
    assert [j["kind"] for j in r.json()["jobs"]] == ["still"] * 3
    r = await server.post(f"/api/projects/{pid}/generate", json={"kind": "music"})
    assert r.status_code == 400  # no soundtrack description
    await server.post(f"/api/projects/{pid}/ops", json={"op": "set_soundtrack", "args": {"prompt": "synths"}})
    r = await server.post(f"/api/projects/{pid}/generate", json={"kind": "music"})
    await wait_jobs(server)
    view = (await server.get(f"/api/projects/{pid}")).json()
    shot = view["film"]["storyboard"]["shots"][0]
    still = view["assets"][shot["still"]]

    # files: full, range, caching, traversal
    url = f"/api/projects/{pid}/files/{still['file']}"
    r = await server.get(url)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert "immutable" in r.headers["cache-control"]
    size = len(r.content)
    r = await server.get(url, headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100
    assert r.headers["content-range"] == f"bytes 0-99/{size}"
    r = await server.get(url, headers={"Range": f"bytes={size - 10}-"})
    assert r.status_code == 206 and len(r.content) == 10
    r = await server.get(f"/api/projects/{pid}/files/../../etc/passwd")
    assert r.status_code in (400, 404)
    r = await server.get(f"/api/projects/{pid}/files/%2E%2E/%2E%2E/etc/passwd")
    assert r.status_code in (400, 404)
    r = await server.get(f"/api/projects/{pid}/files/stills/nothing.png")
    assert r.status_code == 404

    music_id = view["film"]["soundtrack"]["take"]
    r = await server.get(f"/api/projects/{pid}/files/{view['assets'][music_id]['file']}")
    assert r.headers["content-type"] == "audio/flac"
    r = await server.get(f"/api/projects/{pid}/peaks/{music_id}")
    peaks = r.json()
    assert peaks["duration_s"] > 5 and len(peaks["peaks"]) > 1000

    # a clip's filmstrip for the timeline: 12 frames side by side, made on first request
    await server.post(f"/api/projects/{pid}/generate", json={"kind": "clips", "ids": [shot["id"]]})
    await wait_jobs(server)
    view = (await server.get(f"/api/projects/{pid}")).json()
    clip_id = view["film"]["storyboard"]["shots"][0]["draft"]
    r = await server.get(f"/api/projects/{pid}/strip/{clip_id}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    from io import BytesIO

    from PIL import Image

    strip = Image.open(BytesIO(r.content)).convert("L")
    w, h = strip.size
    assert h == 96 and w == 12 * round(96 * 576 / 320 / 2) * 2
    assert strip.crop((w - w // 12, 0, w, h)).getextrema()[1] > 40  # the twelfth frame is there, not padding
    assert (await server.get(f"/api/projects/{pid}/strip/{still['id']}")).status_code == 404

    # titles
    r = await server.post(
        f"/api/projects/{pid}/ops",
        json={"op": "add_title", "args": {"text": "Night Swim", "shot": shot["id"], "start_s": 0.2}},
    )
    tid = r.json()["data"]["id"]
    r = await server.get(f"/api/projects/{pid}/titles/{tid}.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    etag = r.headers["etag"]
    r = await server.get(f"/api/projects/{pid}/titles/{tid}.png", headers={"If-None-Match": etag})
    assert r.status_code == 304
    r = await server.get(f"/api/projects/{pid}/titles/t_nope.png")
    assert r.status_code == 404

    # clips + export
    r = await server.post(f"/api/projects/{pid}/generate", json={"kind": "clips", "ids": [shot["id"]]})
    assert [j["kind"] for j in r.json()["jobs"]] == ["clip"]
    await wait_jobs(server)
    r = await server.post(f"/api/projects/{pid}/export", json={"quality": "draft"})
    job = r.json()["job"]
    await wait_jobs(server)
    jobs = (await server.get("/api/jobs")).json()
    done = next(j for j in jobs if j["id"] == job["id"])
    assert done["status"] == "done", done["error"]
    view = (await server.get(f"/api/projects/{pid}")).json()
    export = view["assets"][done["asset_id"]]
    r = await server.get(f"/api/projects/{pid}/files/{export['file']}")
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
    assert export["meta"]["width"] == 576


async def test_jobs_cancel_routes(server, monkeypatch):
    monkeypatch.setenv("SOLOSTUDIO_MOCK_DELAY", "5")
    pid = await create(server)
    await server.post(f"/api/projects/{pid}/ops", json={"op": "write_storyboard", "args": STORYBOARD})
    jobs = (await server.post(f"/api/projects/{pid}/generate", json={"kind": "stills"})).json()["jobs"]
    r = await server.post(f"/api/jobs/{jobs[1]['id']}/cancel")
    assert r.json()["status"] == "cancelled"
    r = await server.post("/api/jobs/cancel", json={"project_id": pid})
    assert r.json()["cancelled"] == 2
    await wait_jobs(server, 5)
    assert all(j["status"] == "cancelled" for j in (await server.get("/api/jobs")).json())
    r = await server.post("/api/jobs/j_nope/cancel")
    assert r.status_code == 404


async def test_events_stream(server):
    async with server.stream("GET", "/api/events") as resp:
        assert resp.headers["content-type"].startswith("text/event-stream")
        lines = resp.aiter_lines()
        hello = None
        async for line in lines:
            if line.startswith("data: "):
                hello = json.loads(line[6:])
                break
        assert "system" in hello and hello["jobs"] == []

        pid = await create(server)
        await server.post(f"/api/projects/{pid}/ops", json={"op": "write_storyboard", "args": STORYBOARD})
        await server.post(f"/api/projects/{pid}/generate", json={"kind": "stills", "ids": ["1"]})

        seen: list[tuple[str, dict]] = []
        event = None

        async def collect():
            nonlocal event
            async for line in lines:
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: "):
                    seen.append((event, json.loads(line[6:])))
                    if event == "job" and seen[-1][1]["job"]["status"] == "done":
                        return

        await asyncio.wait_for(collect(), 20)
        kinds = {e for e, _ in seen}
        assert {"projects", "project", "job"} <= kinds
        project = next(d for e, d in seen if e == "project")
        assert project["project_id"] == pid and "status" in project["view"]
        statuses = [d["job"]["status"] for e, d in seen if e == "job"]
        assert statuses[0] == "queued" and statuses[-1] == "done"


async def test_system(server):
    r = await server.get("/api/system")
    info = r.json()
    assert info["engine"] == "mock" and info["image"]["ok"]
    assert info["llm"]["ok"] is False  # nothing listens on the dead port


@pytest.fixture
def fake_agent(monkeypatch):
    """Install a fake `solostudio.agent.chat` whose turn applies an op and streams slowly."""
    mod = types.ModuleType("solostudio.agent.chat")
    history: list[dict] = []

    async def run_turn(studio, settings, project_id, message, focus=None):
        user = {"id": "m1", "role": "user", "text": message, "created_at": 0}
        history.append(user)
        yield {"event": "start", "data": {"message": user}}
        studio.apply(project_id, "rename_film", {"title": "By the assistant"})
        studio.apply(project_id, "set_logline", {"logline": "Two edits, one undo step"})
        for i in range(3 if message != "slow" else 200):
            yield {"event": "text", "data": {"delta": f"word{i} "}}
            await asyncio.sleep(0.05)
        reply = {"id": "m2", "role": "assistant", "text": "done", "created_at": 0}
        history.append(reply)
        yield {"event": "done", "data": {"message": reply}}

    mod.run_turn = run_turn
    mod.load_history = lambda d: list(history)
    mod.clear_history = lambda d: history.clear()

    async def llm_health(settings):
        return {"ok": True, "detail": "fake"}

    mod.llm_health = llm_health
    monkeypatch.setitem(sys.modules, "solostudio.agent.chat", mod)
    import solostudio.agent as agent_pkg

    monkeypatch.setattr(agent_pkg, "chat", mod, raising=False)
    return history


async def test_chat_turn_is_one_undo_step(server, fake_agent):
    pid = await create(server)
    rev = (await server.get(f"/api/projects/{pid}")).json()["rev"]
    async with server.stream("POST", f"/api/projects/{pid}/chat", json={"message": "hi"}) as resp:
        assert resp.status_code == 200
        events = await SSE(resp).until(lambda ev: ev[-1][0] == "done")
    assert events[0][0] == "start" and events[-1][0] == "done"
    view = (await server.get(f"/api/projects/{pid}")).json()
    assert view["film"]["title"] == "By the assistant" and view["rev"] == rev + 1
    view = (await server.post(f"/api/projects/{pid}/undo")).json()
    assert view["film"]["title"] == "Night Swim" and view["film"]["storyboard"]["logline"] == ""
    r = await server.get(f"/api/projects/{pid}/chat")
    assert r.json() == {"messages": fake_agent, "busy": False}
    assert (await server.delete(f"/api/projects/{pid}/chat")).json() == {"ok": True}
    assert fake_agent == []


async def test_chat_busy_and_stop(server, fake_agent):
    pid = await create(server)
    async with server.stream("POST", f"/api/projects/{pid}/chat", json={"message": "slow"}) as resp:
        sse = SSE(resp)
        await sse.until(lambda ev: len(ev) >= 3)
        r = await server.post(f"/api/projects/{pid}/chat", json={"message": "again"})
        assert r.status_code == 409
        r = await server.get(f"/api/projects/{pid}/chat")
        assert r.json()["busy"] is True, (r.status_code, r.text)
        assert (await server.post(f"/api/projects/{pid}/chat/stop")).json() == {"ok": True}
        rest = await asyncio.wait_for(sse.rest(), 10)  # the stream ends
        assert not any("event: done" in line for line in rest)
    assert (await server.get(f"/api/projects/{pid}/chat")).json()["busy"] is False


async def test_chat_cancelled_on_disconnect(server, fake_agent):
    pid = await create(server)
    async with server.stream("POST", f"/api/projects/{pid}/chat", json={"message": "slow"}) as resp:
        await SSE(resp).until(lambda ev: len(ev) >= 2)
        assert server.app.state.chat.busy(pid)
    for _ in range(100):
        if not server.app.state.chat.busy(pid):
            break
        await asyncio.sleep(0.05)
    assert not server.app.state.chat.busy(pid)


async def test_chat_unavailable(server, monkeypatch):
    import solostudio.agent as agent_pkg

    monkeypatch.setitem(sys.modules, "solostudio.agent.chat", None)  # import fails
    monkeypatch.delattr(agent_pkg, "chat", raising=False)
    pid = await create(server)
    r = await server.post(f"/api/projects/{pid}/chat", json={"message": "hi"})
    assert r.status_code == 503 and r.json() == {"error": "assistant not available"}
