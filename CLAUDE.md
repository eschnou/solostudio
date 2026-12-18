# SoloStudio

Local AI short-film studio (Apple Silicon). Read `docs/ARCHITECTURE.md` first: it is the contract.

- Backend: `uv run solostudio serve` (port 8765). Tests: `uv run pytest`. Lint: `uv run ruff check src tests`.
- Web: `cd web && npm run dev` (port 5173, proxies /api). Typecheck: `npm run typecheck`. Build: `npm run build`.
- `SOLOSTUDIO_ENGINE=mock` renders placeholders with ffmpeg (no GPU). Use it for all UI work and tests.
  Use `SOLOSTUDIO_HOME=<tmp dir>` so tests never touch real projects in `~/Movies/SoloStudio`.
- Films change only through ops (`src/solostudio/ops.py`); the UI and the assistant share them.
- `models.py` and `web/src/api/types.ts` mirror each other: change them together.
- Real model runs are slow and share one GPU: never run two at once.
