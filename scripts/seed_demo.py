"""Create a demo film through the HTTP API, so there is something to look at.

    uv run python scripts/seed_demo.py [--url http://127.0.0.1:8765] [--no-render] [--finals]

Meant for the mock engine (renders take about a second each); with the real
engine it queues real renders, so use --no-render unless you mean it.
"""

from __future__ import annotations

import argparse
import sys
import time

import httpx

SHOTS = [
    ("Storm front", "A lighthouse stands against a wall of black cloud.",
     "Wide shot of a white lighthouse on a rocky headland, black storm clouds towering behind it, waves breaking on the rocks, last grey daylight",
     "Clouds roll in fast, waves crash against the rocks, the camera pushes in slowly toward the lighthouse", "Wind, heavy surf", 4.0, []),
    ("The light dies", "The lamp flickers and goes dark.",
     "Close-up of the great lighthouse lens, its lamp glowing weakly, rain streaking the glass around it",
     "The lamp flickers twice and goes dark, rain runs down the glass, static camera", "Electrical buzz, then silence, rain", 3.0, []),
    ("Mara looks up", "The keeper notices the darkness.",
     "Medium shot of Mara at a small wooden table, an oil lamp in front of her, looking up toward the ceiling, alarm on her face",
     "Mara raises her head and stands up quickly, the oil lamp flame trembles, slight handheld camera", "Chair scraping, rain on windows", 3.5, ["mara"]),
    ("The stairs", "She runs up the spiral staircase.",
     "Low angle shot up a spiral iron staircase, Mara climbing with a lantern, warm light swinging across curved brick walls",
     "Mara climbs fast, the lantern swings, the camera rises with her around the spiral", "Footsteps on iron, breathing", 5.0, ["mara"]),
    ("By hand", "She lights the lamp by hand.",
     "Close-up of weathered hands holding a burning match to a large wick inside the brass lamp housing, glass prisms catching the flame",
     "The wick catches, the flame grows and the prisms fill with light, slow push in", "Match strike, flame roar", 4.5, ["mara"]),
    ("The beam", "The beam sweeps out over the sea and finds a ship.",
     "Aerial wide shot of the lighthouse at night, a bright beam cutting through rain over a black sea, a small ship's lights in the distance",
     "The beam sweeps across the sea and passes over the distant ship, slow aerial pull back", "Wind, a distant ship horn", 6.0, []),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8765")
    ap.add_argument("--no-render", action="store_true", help="only write the film, queue nothing")
    ap.add_argument("--finals", action="store_true", help="also render final clips for the first half")
    args = ap.parse_args()

    with httpx.Client(base_url=f"{args.url}/api", timeout=120) as c:
        system = c.get("/system").json()
        print(f"backend {system['version']} · engine {system['engine']} · home {system['home']}")
        view = c.post("/projects", json={
            "title": "The Keeper", "idea": "A lighthouse keeper discovers the light has gone out during a storm.",
            "duration_s": 26, "aspect": "16:9", "style": "Moody cinematic", "mood": "tense, then relief",
        }).raise_for_status().json()
        pid = view["film"]["id"]

        def op(op_name: str, /, **a):
            r = c.post(f"/projects/{pid}/ops", json={"op": op_name, "args": a})
            if r.status_code >= 400:
                raise SystemExit(f"{op_name} failed: {r.text}")
            return r.json()

        op("set_look", style_prompt="Cinematic 35mm photograph, anamorphic lens, cold blue storm light against warm lamp light, heavy film grain, deep shadows",
           palette=["#0e1a26", "#27445c", "#d9a441", "#f3e2b3", "#7a2e1f"])
        op("upsert_cast", name="Mara", kind="character",
           description="a lighthouse keeper in her sixties, grey braided hair, weathered face, heavy yellow oilskin coat over a wool sweater")
        op("write_storyboard", logline="When the storm kills the light, an old keeper climbs into the dark to bring it back by hand.",
           shots=[dict(title=t, description=d, keyframe_prompt=k, motion_prompt=m, sound=s, duration_s=dur, cast=cast)
                  for (t, d, k, m, s, dur, cast) in SHOTS])
        op("set_soundtrack", prompt="Slow cinematic underscore, low strings and a lone piano, building tension that resolves into warmth, instrumental", bpm=90)
        view = c.get(f"/projects/{pid}").json()
        shots = view["film"]["storyboard"]["shots"]
        op("add_title", text="The Keeper", kind="title", start_s=0.6, duration_s=2.6)
        op("add_title", text="A SoloStudio film", kind="credits", shot=shots[-1]["id"], start_s=3.0, duration_s=2.5)
        print(f"film {pid}: {len(shots)} shots")
        if args.no_render:
            return 0

        def gen(kind: str, **body):
            jobs = c.post(f"/projects/{pid}/generate", json={"kind": kind, **body}).raise_for_status().json()["jobs"]
            print(f"queued {len(jobs)} {kind} {body.get('quality', '')}".rstrip())

        gen("refs")
        gen("stills")
        gen("music")
        gen("clips", quality="draft", ids=[s["id"] for s in shots[:4]])
        if args.finals:
            gen("clips", quality="final", ids=[s["id"] for s in shots[:2]])
        t0 = time.time()
        while time.time() - t0 < 600:
            active = [j for j in c.get("/jobs").json() if j["status"] in ("queued", "running")]
            if not active:
                break
            time.sleep(0.5)
        failed = [j for j in c.get("/jobs").json() if j["status"] == "failed" and j["project_id"] == pid]
        for j in failed:
            print(f"FAILED {j['label']}: {j['error']}", file=sys.stderr)
        print(f"done in {time.time() - t0:.0f}s → #/p/{pid}/story")
        return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
