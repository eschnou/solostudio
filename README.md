# SoloStudio

Make a short film on your own Mac. Write an idea, shape the storyboard with a
local assistant, then generate the stills, the music and the video with local
models, arrange on a timeline, produce your final HD video.

Everything runs on your machine. Nothing is sent anywhere.

<table><tr><td width="560">

https://github.com/user-attachments/assets/41144fcb-7b1a-4911-bf01-c79bb595476c

</td></tr></table>

```
idea ─▶ storyboard ─▶ look & cast ─▶ stills ─▶ soundtrack ─▶ draft video ─▶ final video ─▶ titles ─▶ export
         (assistant)                  (FLUX)     (ACE Music)   (LTX, small)   (LTX)          (ffmpeg)
```

## Status

Early release. Built and tested on one machine: a MacBook Pro M5 Pro with 48 GB.
It makes 15 to 60 second films end to end. Expect rough edges:

- The camera is locked in every shot for now; all movement comes from the subjects.
- Image and video models do not always follow the prompt. The assistant can
  check the stills against the story and fix what does not fit, but it misreads
  a picture now and then.
- A recurring object can change size from shot to shot.

## Requirements

- An Apple Silicon Mac. 48 GB of memory is what it was built on; less has not been tried.
- About 180 GB of free disk for the models (language model 36 GB, image 18 GB,
  video 47 GB for drafts and 70 GB for finals, plus music).
- [uv](https://docs.astral.sh/uv/), `ffmpeg`, and Node.js to build the web app.

## Models

SoloStudio has been tested with these models only. Each is a conversion for
Apple Silicon of an original model, run by its own tool:

| For | Model as run | Original model | Run with |
| --- | --- | --- | --- |
| Assistant | [Youssofal/Qwen4-35B-A3B-MTPLX-Optimized-Speed](https://huggingface.co/Youssofal/Qwen4-35B-A3B-MTPLX-Optimized-Speed) | [Qwen/Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B) | [MTPLX](https://github.com/youssofal/mtplx) |
| Stills | [mflux-community/flux-3-image-klein-mflux-q8](https://huggingface.co/mflux-community/flux-3-image-klein-mflux-q8) | [black-forest-labs/flux-3-image-klein](https://huggingface.co/black-forest-labs/flux-3-image-klein) | [mflux](https://github.com/filipstrand/mflux) |
| Draft video | [dgrauet/ltx-2.5-mlx-q4](https://huggingface.co/dgrauet/ltx-2.5-mlx-q4) | [Lightricks/LTX-2.5](https://huggingface.co/Lightricks/LTX-2.5) | [ltx-2-mlx](https://github.com/dgrauet/ltx-2-mlx) |
| Final video | [dgrauet/ltx-2.5-mlx-q8](https://huggingface.co/dgrauet/ltx-2.5-mlx-q8) | [Lightricks/LTX-2.5](https://huggingface.co/Lightricks/LTX-2.5) | [ltx-2-mlx](https://github.com/dgrauet/ltx-2-mlx) |
| Music | [ACE-Music/ACE-Music-V1-Flash](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash), 8-bit | the same | [ACE Music](https://github.com/ACE-Music/ACE-Music-V1-Flash) |

The assistant can be any OpenAI-compatible server with tool calling and vision
(see "Settings"), but no other language model has been tried.

## Install

**1. The models and their tools.** SoloStudio drives four local tools. Each is
installed on its own:

```sh
brew install ffmpeg

# Assistant: MTPLX with Qwen 4 35B-A3B
brew install youssofal/mtplx/mtplx
mtplx pull Youssofal/Qwen4-35B-A3B-MTPLX-Optimized-Speed

# Stills: mflux with FLUX 3 Image Klein
uv tool install mflux
uvx --from huggingface_hub hf download mflux-community/flux-3-image-klein-mflux-q8

# Video: ltx-2-mlx with LTX-2.5 (q4 for drafts, q8 for finals)
git clone https://github.com/dgrauet/ltx-2-mlx ~/.solostudio/tools/ltx-2-mlx
(cd ~/.solostudio/tools/ltx-2-mlx && uv sync --all-extras)
uvx --from huggingface_hub hf download dgrauet/ltx-2.5-mlx-q4
uvx --from huggingface_hub hf download dgrauet/ltx-2.5-mlx-q8

# Music: ACE Music Flash (app or terminal install)
# https://github.com/ACE-Music/ACE-Music-V1-Flash#install
```

**2. SoloStudio.** Run it from a clone:

```sh
git clone <this repository> solostudio && cd solostudio
uv sync
(cd web && npm install && npm run build)
```

**3. Check the setup.**

```sh
uv run solostudio doctor
```

It lists every tool and model, says what is missing and prints the command that
fixes it. Nothing is loaded or rendered.

## Run

```sh
uv run solostudio serve        # → http://127.0.0.1:8765
```

You do not need to start the models yourself: the app starts the assistant and
the music service when it needs them.

## Make a film

1. **Idea.** On the home page, write the idea and pick a length and a format.
   The assistant drafts the title, the look, the cast and a storyboard.
2. **Story.** Read the storyboard. Edit any shot by hand or ask the assistant
   ("make shot 3 a close-up", "the ending should be quieter"). Each shot has a
   caption for its still and a description of the action. The still is normally
   the clip's first frame; set it to the last frame for an entrance or a reveal
   (the clip then ends on your picture), or to the midpoint.
3. **Stills.** "Generate stills" on the Story page paints a reference picture for each character
   and prop, then one still per shot. Ask the assistant to "check the stills and
   fix what doesn't fit" before going further: a clip goes wrong when its still
   contradicts the action.
4. **Sound.** Generate the soundtrack from its description; it plays under the film.
5. **Edit.** "Render drafts" on the Edit page animates every shot at low resolution, about 40 s
   a shot. The timeline plays whatever exists (still, draft or final), so you
   can judge the cut early. Add titles and credits here.
6. **Deliver.** "Produce film" renders the final clips and exports the film as
   an MP4. "Export a draft" cuts what exists so far, to watch it anywhere.

Films live in `~/Movies/SoloStudio/<film>/` as a readable `film.yaml` plus the
generated stills, clips, music and exports.

## Memory

The language model holds about 27 GB that macOS cannot page out. A video
render needs 15 to 25 GB and a still 8 to 20 GB, depending on its size and its
reference pictures. On a Mac with less than 60 GB they rarely fit together, so
the app swaps them:

- Before a render that does not fit beside the language model, it stops the
  model (a few seconds). A small still with few references can fit, and then
  the model stays loaded; a clip never does on 48 GB.
- When you next write to the assistant it starts it again (about 30 s). If a
  render is running, the assistant waits for it to finish first.
- A render that would not fit in free memory does not start: the job fails
  with an explanation instead of pushing the Mac into swap.

With 64 GB or more the model stays loaded (`llm.release_for_renders` overrides
that either way). Set `llm.managed: false` to start and stop the model server
yourself.

## Settings

Defaults work if you installed the tools as above. To change something, create
`~/.solostudio/config.yaml` with the same structure as `Settings` in
`src/solostudio/config.py`. For example:

```yaml
home: ~/Movies/SoloStudio            # where films are kept
llm:
  base_url: http://127.0.0.1:8000/v1 # any OpenAI-compatible server with tool calling and vision
  managed: false                     # you start and stop the model server yourself
video:
  repo: ~/code/ltx-2-mlx             # the ltx-2-mlx checkout
image:
  detail: fast                       # small stills, about three times quicker
```

Some of it can also be set with environment variables: `SOLOSTUDIO_HOME`,
`SOLOSTUDIO_PORT`, `SOLOSTUDIO_LLM_URL`, `SOLOSTUDIO_LLM_MODEL`,
`SOLOSTUDIO_LTX_REPO`, `SOLOSTUDIO_STILLS=fast`, `SOLOSTUDIO_ENGINE=mock`.

Fast stills (768×432 instead of 1280×720) are for working out a story.
Switching back repaints every still, so the pictures change.

## What to expect

Measured on an M5 Pro with 48 GB. One render runs at a time.

| Step | Time |
| --- | --- |
| First draft by the assistant | 1 to 3 min, longer films at the top |
| Waking the assistant after renders | about 30 s |
| Cast reference picture | about 20 s |
| Still, 1280×720 | 55 s with one reference, 90 s with two |
| Still, fast (768×432) | about 40 s |
| Soundtrack, 60 s of music | about 1 min |
| Draft clip, 6 to 8 s (576×320) | about 40 s |
| Final clip, 6 s (768×448) | about 2 min |
| Final clip, High (1024×576), 5 s | about 3.5 min |

A 60 second film of nine shots took about 6 min for stills, 6 min for draft
clips and 20 min for final clips.

## Develop

```sh
scripts/dev.sh --mock         # backend + Vite dev server with a placeholder engine (no GPU)
uv run pytest                 # backend tests (mock engine, no GPU, no language model)
uv run ruff check src tests
cd web && npm run typecheck && npm run build

SOLOSTUDIO_LIVE_LLM=1 uv run pytest tests/test_agent_live.py   # the assistant against the real model
uv run python scripts/chat_repl.py --brief a                   # talk to the assistant in a terminal
uv run python scripts/seed_demo.py                             # build a demo film through the HTTP API
```

`SOLOSTUDIO_ENGINE=mock` renders labelled placeholder stills, clips and tones
with ffmpeg in about a second each, so the whole app can be exercised without
the models. `docs/ARCHITECTURE.md` explains how it works, including how
prompts are composed and why; `docs/DESIGN.md` describes how it is meant to feel.

## Licence

SoloStudio is released under the [MIT licence](LICENSE).

The models and tools it drives are separate projects with their own licences
and terms, which also govern what you may do with the films you make. Check
them before you publish or sell anything: MTPLX and the Qwen model, mflux and
FLUX, ltx-2-mlx and LTX, ACE Music. The table under "Models" links to each.
