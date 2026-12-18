# SoloStudio product design

What each screen is for and how it behaves. Visual language: `web/src/styles/tokens.css`
(read its header comment). Primitives: `web/src/ui`. Data and API: `docs/ARCHITECTURE.md`.

## The idea of the app

One person, one machine, one film, worked on in four stages that each do one
thing: Story (the storyboard), Sound (the soundtrack), Edit (the cut, on a
timeline you can play) and Deliver (the export). The film changes by typing into
fields, dragging on the timeline, or telling the assistant. Rendering is slow, so the UI never
blocks on it: you queue, keep editing, and material "develops" in place.

Design principles:

1. **The picture is the brightest thing.** Dark neutral chrome, colour only where
   it carries meaning (amber = action/selection/playhead; blue/violet/green pips
   = still/draft/final; yellow = out of date; red = failed).
2. **Direct manipulation over forms.** Edit text where it is shown. Commit on
   blur. No "Save" buttons anywhere. Undo (⌘Z) covers every film change,
   including the assistant's.
3. **Every state is honest.** A slot is missing, queued, rendering (with
   progress and ETA), ready, or out of date — and looks like it. Stale material
   stays visible (greyed) and playable until it is replaced.
4. **The assistant is a collaborator in the margin**, not the interface. Its
   changes land in the film and animate in; its chat is short.
5. **Density of a pro tool, calm of a writing app.** 13px base, hairlines,
   generous line-height in prose fields, no decorative gradients, no emoji.

Copy: sentence case, plain words, no exclamation marks. Buttons say what happens
("Generate stills", "Render 5 drafts", "New take"). Durations as `4s`, `31.5s`,
`1m 12s`; playhead as `00:12.4`.

## Home

The front door. Top-left brand, top-right model status.

- **Composer** (centre, the hero): serif display line "What are we making?" above a
  large card with a multi-line idea field (autofocus, placeholder with an example
  idea), then one row of quiet controls: Length (15s · 30s · 45s · 60s, default
  30s), Format (16:9 · 9:16 · 1:1 · 4:5 · 21:9 drawn as small outlined rectangles
  in the right proportion), Style (free text with a few suggestions such as
  Cinematic, Documentary, Anime, Stop-motion, Noir, Product film, Dreamlike), and
  the primary button "Draft the film" (⌘↵). It creates the project, opens it on
  Story and sends the idea to the assistant as the first message (see Assistant
  → kickoff). A text link "or start with an empty film" creates without the
  assistant.
- **Films**: a grid of cards under the composer — poster (first still, film
  aspect letterboxed into a 16:9 card) or a typographic placeholder (title in
  serif on a dark card), title, `31s · 8 shots · 2 h ago`. Click opens. A "…"
  menu on hover: Duplicate, Show in Finder, Delete (confirm; goes to the trash
  folder).
- When the backend is unreachable, say so plainly with the command to start it.

## Studio shell (exists: `web/src/app`)

Top bar: brand (home), film title (edit in place), duration · shots; stage tabs
Story / Sound / Edit / Deliver (keys 1–4); render queue, model status, undo/redo,
timeline toggle (T, on Edit), assistant toggle (A). Body: stage workspace, on
Edit the timeline under it (resizable, collapsible), the assistant on the right
(resizable, collapsible). Each stage has one job: Story is the storyboard, Sound
the soundtrack, Edit the cut, Deliver the export. Space plays/pauses from anywhere outside text fields.

## Story

Where the film is written. A single scrolling column (max ~1100px, centred) plus
the shot inspector on the right when a shot is selected.

1. **Logline** — serif, large, edit in place. Placeholder: "The film in one sentence".
2. **Brief** — a compact summary row (`30s · 16:9 · Moody cinematic · tense`) that
   expands into the editable brief (idea, length, format, style, mood, notes).
   Expanded by default while the storyboard is empty.
3. **Look** — the style bible: "Style" (one short line appended to every still)
   and the palette as swatches. No camera field: the camera is written shot by
   shot (locked for now), because a line added to every clip makes every shot
   move the same way. One line of help: "One style line added to every still,
   so shots belong together."
4. **Cast** — a row of cards: reference image (or a placeholder with "Generate"),
   name, kind (character / location / prop), description. Reference shows
   progress while rendering and a "New take" action on hover. A location has no
   picture: its card shows a pin and "Written into each shot", since a picture
   of the place would put the same view behind every shot. "+ Add" at the
   end. Removing asks for confirmation when shots use the member.
5. **Storyboard** — header: `8 shots · 31.5s of 30s` (the figure turns yellow when
   more than 10% off the target), actions "Generate stills" (primary while any
   still is missing or out of date, with the count) and "Add shot". Then a
   responsive grid of shot cards (min 230px): picture (`ShotThumb`), number and
   title, description clamped to 3 lines, duration, cast names. Click selects
   (amber ring) and opens the inspector; drag to reorder; hover reveals
   duplicate / delete. New shots animate in, so the assistant's work is visible
   as it happens.
   Empty state: "No storyboard yet" with "Ask the assistant to draft it" and
   "Add a shot".

## Shot inspector (shared by Story and Edit)

A 380px panel. Header: `Shot 3 of 8`, previous/next, a "…" menu (Duplicate,
Delete), close. Then:

- **Title** (edit in place) and **Beat** (the description).
- **Still**: the picture large; under it the takes strip (every still made for
  this shot, the selected one ringed; click to switch, hover to delete).
  Actions: "Generate" when missing, "Re-render" when out of date, "New take"
  when ready. Under "Details": the exact prompt sent, seed, render time.
- **Still prompt** (keyframe), **Motion prompt**, **Sound** — prose fields with
  one-line hints of what belongs in each: "framing, subject and action,
  background, light" and "what happens next, beat by beat (the camera is
  locked)".
- **Length**: slider 1–10s with a numeric readout; shows the frame count.
- **Cast**: toggle chips. **Transition in**: Cut / Fade.
- **Clips**: two rows, Draft and Final, each with state, a small player for the
  selected take, takes when there are several, and the action ("Render draft",
  "Re-render", "New take"). A clip row is disabled with "Needs a still" when
  there is none.
- **Ask the assistant** chips at the bottom ("Punch up the still prompt", "Make
  it shorter", "Give me an alternative") that send a message with this shot as
  focus.

## Assistant

Header: "Assistant", model name (muted), a menu (Clear conversation). Body:

- User messages: right-aligned, quiet bubble. Assistant messages: plain prose on
  the panel (light markdown: paragraphs, **bold**, lists, `code`).
- **Tool activity** inside an assistant turn is a compact list of one-liners,
  each with a state icon (spinner / check / cross) and the op summary
  ("Storyboard written: 8 shots, 31.5s"). Clicking a line that names a shot
  selects that shot.
- **Thinking** is collapsed: "Thinking…" with a subtle shimmer while it streams,
  then "Thought for 14s", expandable.
- Composer: auto-growing field, Enter sends, ⇧Enter newline, Stop while a turn
  runs. A focus chip above it ("Shot 3 · The lamp", removable) when a shot is
  selected: it is sent as `focus`. Suggestions appear as chips when the
  conversation is empty or the film is at an obvious step: "Draft the
  storyboard", "Tighten it to 30s", "Review the stills", "Add an opening title",
  "Write the soundtrack".
- Offline (system.llm.ok false): a banner with the reason and the composer disabled.
- **Kickoff**: after "Draft the film" on Home, the idea is sent automatically as
  the first message once the project is open.

## Timeline (at the bottom of Edit)

A ruler and three tracks with a shared time scale; fits the whole film by
default, zoomable (slider and ⌘-scroll), horizontal scroll when zoomed.

- **Transport** (left of the ruler): play/pause, `00:12.4 / 00:31.5`.
- **Shots**: blocks proportional to duration, still as the background (cover,
  dimmed toward the right so text reads), number + title, duration, slot pips,
  a thin progress bar while a clip of that shot renders. Click selects the shot
  and moves the playhead to it. Drag the right edge to retime (1–10s, live
  readout, snaps to the beat grid when music is present and snapping is on).
  Drag a block to reorder.
- **Music**: waveform of the selected take with beat ticks (bars stronger),
  `112 BPM · A minor`; empty hint when there is none.
- **Titles**: blocks you can drag to move and resize; click selects the title
  and opens its editor (Edit stage); double-click empty space adds one.
- **Playhead**: amber needle across the tracks; drag in the ruler to scrub.
- Keys: ← / → previous / next shot, Home / End.

## Monitor

The film at the playhead with the best material each shot has (final > draft >
still with a slow push-in > a dark card with the shot's title), title overlays
on top (the backend's PNGs, so the preview matches the export), music and clip
sound mixed at the film's levels, fades applied. Letterboxed in the film's
aspect on a black surround. A small corner label says what is on screen for the
current shot (Still · Draft · Final, "out of date" when stale). Controls under
it: play/pause, scrubber, timecode, loop, source (Auto · Final · Draft ·
Stills), mute, fullscreen.

## Sound

Left: the soundtrack — description (prose), "Instrumental" or lyrics, tempo (Auto
or BPM), "Generate" / "New take". Takes list: play/pause audition, small
waveform, `112 BPM · A minor · 0:32`, select, delete; a warning when a take is
shorter than the film. Right: a medium monitor (watch the animatic with the
music), then **Cut to the music** (BPM, "Snap cuts to beats" / "to bars", grid
nudge, music start offset) and **Mix** (music level, clip-sound level, fade in,
fade out — audible immediately in the monitor).

## Edit

The cutting room: monitor in the centre, a status strip above it (`Stills 8/8 ·
Drafts 3/8 · Finals 0/8` with "Render drafts" / "Render finals" actions that
show how many will be queued), and a right panel with two tabs:

- **Shot** — the shot inspector for the selected shot (hint when none).
- **Titles** — the list of titles (text, kind, when), "Add" with presets (Opening
  title, Caption, Lower third, Credits) placed at the playhead, and the editor
  for the selected one: text, kind, position, font (each option set in its own
  face), size, colour swatches, uppercase, scrim, start, length, fade, and
  "Attach to shot" so it follows the shot when the cut changes.

## Deliver

A centred column.

- **Checklist**: Stills, Final clips, Soundtrack, Titles — each with count and
  state, and what is missing.
- **Resolution**: Standard / High with pixel sizes for the film's format (changing
  it makes final clips out of date; say so).
- **Produce film** (primary, large): renders everything missing at final quality,
  then exports. While it runs: one progress block for the whole production
  (current step, `3 of 9`, time left, Cancel). Secondary: "Export now with what
  is there" and "Export a draft".
- **Exports**: newest first — a player, file name, size, length, when; "Show in
  Finder", "Download", delete.

## Render queue (top bar)

Hidden when idle. While rendering: a compact pill `Rendering 2 of 7 · 1m 20s` with
a progress ring; click for the list (running with progress, queued, recently
finished, failed with the error), cancel per job and "Cancel all". A failed job
also raises a toast.
