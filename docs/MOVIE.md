# Movie mode (v2.8) — built by JUJUMAN

Movie mode turns a story idea, a script or a hand-written shot list into a short film: separate shots, characters speaking their own lines, sound design, title card and credits. It replaces the v2.6 "one narrated clip per scene" as the default (`engines.video.movie`, Settings → Drama Video → Movie mode; `aio-hub video make --classic` keeps the old mode).

## Pipeline
1. **Plan**: the local brain model converts the story into a shot list (deterministic coverage fallback: establishing → medium / close-up / over-the-shoulder per line). Review and edit it in Settings → Drama Video (① Plan shots) or `aio-hub video plan story.txt --runtime 180 --out shots.txt`.
2. **Cast**: every character gets a different installed Piper voice (male/female pools), with pitch/speed variants when voices run out ("deep", "old", "young" tags shift them). No narrator unless `Narrator: on` / the setting.
3. **Voices first**: each line is synthesized, then shot lengths are set from the real line lengths (lines never overlap, never cross a shot cut; long exchanges are split into reverse-angle shots of ≤ 5 s).
4. **Runtime**: shots are stretched toward their planned length, then up to 5 s, then cutaway coverage shots are added until the requested length (e.g. 3:00) is reached exactly. If the dialogue alone is longer, the film runs long and says so.
5. **Picture**: the official model for the tier (LTX-Video 2B on 16 GB; Wan above). LTX-Video 2B and Wan 2.2 TI2V-5B run **image-to-video** from an SD-Turbo keyframe per shot (fixed per-character seed); a character reference sheet (`*.cast.png`) is saved with the film. Wan 2.1 has only text-to-video, so it uses fixed seeds + identical character text. Model clips (2 s on a 4 GB GPU) are slowed ≤ 1.6× and then held to fill a shot.
6. **Edit**: 1280×720, cuts, fade through black between scenes (`Transition: cut` to disable), title card ("JUJUMAN presents"), scrolling credits (cast + voices + model), 2.39:1 letterbox, grade preset (war / warm / cool / noir / none) or your own `.cube` LUT in `data/luts/`, JUJUMAN watermark in the **top** bar — subtitles are always at the bottom, so they can no longer overlap (this also fixes classic mode).
7. **Sound**: dialogue track + ambience beds (rain, wind, crowd) + SFX hits (gunfire, explosions, footsteps) + a simple procedural score, with music/ambience side-chain **ducked** under dialogue.
8. **Hand-off**: the result carries `handoff = {to: "editor", video, srt, timeline}`; `*.timeline.json` lists every shot's start/length and every line, so the Editor agent can cut at shot boundaries.

Storyboard (SD-Turbo stills with camera moves) is only a fallback and every frame is labelled **"PREVIEW - storyboard stills, not motion"**, the file name ends in `-preview`.

## Shot-list format
```
Title: Betrayal
Style: gritty war film, muted colours, 35mm grain
Runtime: 3:00
Narrator: off
Characters:
- Elias (male): young soldier, olive uniform
- Mira (female, voice: en_US-amy-medium): field nurse, white armband
Scene 1 - EXT. TRENCH - NIGHT
Sound: rain, wind, gunfire
Music: tense            (tense | sad | hopeful | epic | none)
Shot 1 [establishing, 4s] slow aerial drift | A muddy trench under rain
Shot 2 [close-up, 3s, sfx: explosion] static | Elias flinches as a shell lands
  ELIAS: Hold the line until dawn.
```
Shot types: establishing, wide, medium, close-up (CU/MCU), ots (over-the-shoulder), tracking, insert.

## Sound licences
All ambience, SFX and music are **synthesized at render time by ffmpeg filters** (noise generators, filters, envelopes and sine chords — see `SFX_RECIPES` and `score_expr` in `hub/aiohub/movie.py`). No recorded samples are shipped or downloaded, so there is nothing copyrighted; the output is yours. You may drop your own **CC0 / public-domain** WAVs into `data/sfx/<rain|wind|crowd|gunshot|explosion|footsteps>.wav` to replace a recipe — you are responsible for their licence. Voices: Piper voices from `rhasspy/piper-voices` (each voice's MODEL_CARD lists its dataset licence); the voice add-on now also fetches en_US-ryan, en_US-amy, en_GB-northern_english_male and en_US-lessac for casting.

## Guardrails
Every shot, line, character description and the raw request go through the same content screen as before; requests to clone or imitate a real person's voice or face, face-swap or deepfake are refused (there is no reference-audio or face input at all). Only the official, safety-intact upstream video repos can be downloaded; there is no switch to turn filtering off.

## Honest render times (HP Pavilion, 16 GB RAM, GTX 1050 4 GB)
LTX-Video 2B runs with sequential CPU offload in fp32 (Pascal has no fast fp16) at 512×320, 49 frames (2 s) per clip:
- **~14–15 min per shot** (≈ 14 min clip + ≈ 25 s keyframe), estimated by the planner; real numbers vary ±50 %.
- A **3-minute film ≈ 47 shots ≈ 11–12 hours** (overnight). Sound, voices and editing add only a few minutes.
- Wan 2.1 1.3B on the same laptop: ≈ 46 min per shot, ≈ 36 h for 3 minutes — not practical.
- Storyboard preview: ≈ 25 s per shot (≈ 20 min for 3 minutes), but no motion.
Not yet measured on real hardware: these come from the planner's FLOP model, not a run.
