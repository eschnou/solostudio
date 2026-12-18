"""Measured timings on the target machine, in one place.

Machine: MacBook Pro M5 Pro, 48 GB, with the 36 GB Qwen LLM (mtplx) loaded and the
ACE Music service resident. Every number below comes from a real run; the
functions turn them into expected seconds per phase. The phase durations are both
the ETA (`estimate_s`) and the weights of the progress bar, so a bar moves at a
roughly constant speed.

Measurements (wall time from process start, peak = tool-reported peak Metal):

FLUX-3 Klein q8, 16 steps (mflux-generate-flux3)
  768x432                     16.1 s  (silent load ~3.5 s, 16 steps 12.2 s, save 0.4 s)  peak 6.1 GB
  768x448                     15.7-18.5 s (load 4.7 s, 0.6-0.9 s/step: the LLM shares the GPU)  peak 6.2 GB
  edit, 1 ref 768x448, 768x448  26.7-33.6 s (1.6-1.7 s/step)                                  peak 7.25 GB

LTX-2.5 distilled two-stage (ltx-2-mlx generate --distilled --low-ram, I2V)
  q4 512x256x49               37.2 s  startup ~4 s, Gemma load 1.6, encode 6.7, transformer 0.3,
                                      stage 1 8 x 1.2 s (+4 s warm-up) over 224 tok,
                                      stage 2 3 x 2.8 s over 896 tok, decode 3.2 s   peak 9.3 GB
  q8 768x448x121             110.0 s  encode 6.6, stage 1 8 x 4.3 s over 1344 tok,
                                      stage 2 3 x 16.8 s over 5376 tok, decode 14.1 s  peak 17.65 GB
  q4 576x320x97, 8+3 steps     59.3 s  stage 1 8 x 2.2 s over 585 tok, stage 2 3 x 8.0 s over 2340 tok,
                                      decode 6.4 s   peak 13.8 GB
  q4 576x320x97, 8+1           44.1 s
  q4 576x320x97, 4+1 (draft)   31.7 s  (same with LTX2_COMPUTE_DTYPE=float16); via the engine 28.2 s
  q8 1024x576x121 (high)      207.0 s  encode 7.4, stage 1 8 x 8.2 s over 2304 tok,
                                      stage 2 3 x 34.8 s over 9216 tok, decode 25.0 s (tiled)
                                      peak 21.2 GB; free memory dipped to 10 % with the LLM loaded
  Least-squares fit of s/forward over all points: 0.86 + 0.00246 n + 1.3e-7 n^2 (n = video tokens).

ACE Music V1 Flash 8-bit (HTTP service, abc score on)
  20 s instrumental           33.2 s  queue/warm 6.5, plan 1.5, abc 10.9, music tokens 3.2,
                                      DiT 9.1, decode 1.0; output exactly 20.000 s
  20 s instrumental, cold      67.1 s  service start 43.0 s, then plan 0.5, abc 4.6, tokens 2.0,
                                      DiT 6.5, decode 1.5, download 0.1; output exactly 20.000 s
"""

from __future__ import annotations

# ---------------------------------------------------------------- stills (mflux)

STILL_STARTUP_S = 4.5  # process start + model load, prints nothing
STILL_STEPS = 16  # FLUX-3 Klein distilled default
STILL_STEP_S_BASE = 0.25  # per step, fixed part
STILL_STEP_S_PER_MPX = 1.05  # per step, per megapixel
STILL_SAVE_S = 0.5
EDIT_ENCODE_S_PER_REF = 1.5  # VAE-encoding a reference image
EDIT_STEP_FACTOR_PER_REF = 1.0  # each reference adds its tokens to every step (1 ref ~ 2x per step)


def still_step_s(width: int, height: int, refs: int = 0) -> float:
    mpx = width * height / 1e6
    return (STILL_STEP_S_BASE + STILL_STEP_S_PER_MPX * mpx) * (1 + EDIT_STEP_FACTOR_PER_REF * refs)


def still_phases_s(width: int, height: int, refs: int = 0, steps: int | None = None) -> dict[str, float]:
    n = steps or STILL_STEPS
    return {
        "load": STILL_STARTUP_S + EDIT_ENCODE_S_PER_REF * refs,
        "denoise": n * still_step_s(width, height, refs),
        "save": STILL_SAVE_S,
    }


# ---------------------------------------------------------------- clips (LTX)

LTX_STARTUP_S = 0.6  # uv run + imports + snapshot check (until the first log line)
LTX_TEXT_LOAD_S = 1.6
LTX_ENCODE_S = 5.5  # Gemma prompt encoding, independent of the clip
LTX_TRANSFORMER_LOAD_S = 0.4
LTX_WARMUP_S = 0.5  # extra on the first step of stage 1
# Seconds per transformer forward = A + B * video tokens (+ C * tokens^2 for attention).
LTX_FWD_A = 0.86
LTX_FWD_B = 0.00246
LTX_FWD_C = 1.3e-7
LTX_Q4_FACTOR = 1.0  # q4 vs q8 per-forward cost under --low-ram (streaming dominates)
LTX_DECODE_S_BASE = 0.5
LTX_DECODE_S_PER_MPXF = 0.33  # per million pixel-frames (VAE decode + audio + mux)


def ltx_tokens(width: int, height: int, frames: int, stage: int) -> int:
    """Video tokens of a distilled two-stage pass: stage 1 runs at half resolution.
    Latents are 32x spatial, 8x temporal (+1)."""
    latent_frames = (frames - 1) // 8 + 1
    scale = 64 if stage == 1 else 32
    return (width // scale) * (height // scale) * latent_frames


def ltx_forward_s(tokens: int, quantized_4bit: bool = False) -> float:
    t = LTX_FWD_A + LTX_FWD_B * tokens + LTX_FWD_C * tokens * tokens
    return t * (LTX_Q4_FACTOR if quantized_4bit else 1.0)


def ltx_phases_s(width: int, height: int, frames: int, stage1_steps: int, stage2_steps: int,
                 q4: bool = False) -> dict[str, float]:
    t1 = ltx_tokens(width, height, frames, 1)
    t2 = ltx_tokens(width, height, frames, 2)
    return {
        "start": LTX_STARTUP_S + LTX_TEXT_LOAD_S,
        "encode": LTX_ENCODE_S,
        "load": LTX_TRANSFORMER_LOAD_S,
        "stage1": LTX_WARMUP_S + stage1_steps * ltx_forward_s(t1, q4),
        "stage2": stage2_steps * ltx_forward_s(t2, q4),
        "decode": LTX_DECODE_S_BASE + LTX_DECODE_S_PER_MPXF * width * height * frames / 1e6,
    }


# ---------------------------------------------------------------- music (ACE)

MUSIC_START_S = 3.0  # request accepted -> plan starts (0.5 s warm, 6.5 s after a long idle)
MUSIC_PLAN_S = 1.5
MUSIC_ABC_S_PER_S = 0.4  # score tokens, per second of music
MUSIC_TOKENS_S_PER_S = 0.16  # music tokens (25/s of audio)
MUSIC_DIT_S_PER_S = 0.46
MUSIC_DECODE_S_PER_S = 0.06
MUSIC_SERVICE_START_S = 43.0  # `acemusic service start` until ready (measured 43.0 s)


def music_phases_s(duration_s: float) -> dict[str, float]:
    d = max(duration_s, 1.0)
    return {
        "start": MUSIC_START_S,
        "plan": MUSIC_PLAN_S,
        "abc": MUSIC_ABC_S_PER_S * d,
        "tokens": MUSIC_TOKENS_S_PER_S * d,
        "dit": MUSIC_DIT_S_PER_S * d,
        "decode": MUSIC_DECODE_S_PER_S * d + 0.5,
    }
