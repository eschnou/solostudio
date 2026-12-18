# API notes (details beyond ARCHITECTURE.md)

- **Errors**: request-body validation errors are `400 {"error"}` (not FastAPI's 422). Unknown project, asset,
  title or job is 404. `OpError` / invalid `film.yaml` is 400.
- **Undo/redo** with nothing to undo/redo returns the unchanged `ProjectView` (no error).
- **Assets** in `ProjectView.assets` include exports (`kind: "export"`, `file: "exports/<slug>-<quality>-<ts>.mp4"`,
  `meta: {width, height, fps, duration_s, has_audio, size_bytes}`). Exports are the only assets not tied to a slot.
- **Slot resolution** uses the *resolved* film: a clip request is built from the still the shot actually shows (the
  ready or stale still slot), and a still from each cast member's resolved ref. Undoing a take selection never
  strands takes that still match by hash.
- **`generate`**: `ids` accept shot ids or 1-based numbers (`"2"`), cast ids or names. Explicit `ids` are always
  queued; if the asset already exists the job finishes immediately with `message: "Already rendered"`.
  `kind: "music"` without a soundtrack prompt → 400. `force` rerolls seeds in one undo step.
- **Jobs**: `GET /api/jobs` lists running, then queued in run order, then the 50 most recent finished (newest
  first). Coalescing returns the already-queued job (same id). `eta_s` is set from the engine estimate at start,
  then extrapolated from progress.
- **`GET /api/system?refresh=true`** forces a health check. The `hello` event may carry a placeholder
  (`detail: "checking…"`, `ok: false`) before the first check; a `system` event follows.
- **`projects` event** is also sent after undo/redo and `film.yaml` edits that change the title.
- **Files**: `stills/ clips/ refs/ music/ exports/` are served `immutable`; other project files `no-cache`.
  Dot-files and `..` segments → 400.
- **Titles**: `GET …/titles/{id}.png` is rendered at the canvas size; `ETag` = content hash, `Cache-Control:
  no-cache` (the URL is stable while the title changes), `If-None-Match` → 304. Add `?v=<rev>` to bust the
  browser cache if needed. `Title.size` is relative to the kind's base size (title 1.0, subtitle 0.66,
  lower_third 0.6, caption 0.55, credits 0.62 × canvas height × 0.07). `credits` with an even line count render as
  role/name pairs.
- **Chat**: `POST …/chat` → 409 when a turn is running, 400 on an empty message, 503 `{"error": "assistant not
  available"}` when the agent package cannot be imported (all chat routes). `DELETE …/chat` → 409 while busy.
  Closing the stream cancels the turn. Everything the assistant changes in a turn is one undo step.
