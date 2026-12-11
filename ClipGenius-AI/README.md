# ClipGenius AI

Turn long videos into captioned short-form clips (9:16, 1:1 or 16:9) for TikTok, YouTube Shorts, Instagram Reels and YouTube, **entirely on your Mac**.
No subscriptions, no paid APIs, no cloud uploads.

**Upload video → Find clips → Generate captions → Export MP4s**

| | |
|---|---|
| Cost | $0. Everything is free and open source |
| Runs on | Apple Silicon Macs, including the 8 GB MacBook Neo (A18 Pro); developed and tested on one |
| Privacy | Videos never leave your computer. The only download is the free speech model, once |
| Stack | React (Vite) · Python (FastAPI) · FFmpeg · whisper.cpp · OpenCV · Pillow |

---

## Installation

You need macOS with [Homebrew](https://brew.sh) installed. In Terminal:

```bash
cd path/to/clipgenius
./setup.sh
```

`setup.sh` is safe to re-run. It:

1. Checks for **FFmpeg** and **whisper.cpp** and, *only if you say yes*, installs them with `brew install ffmpeg whisper-cpp`.
2. Creates a private Python environment in `backend/.venv` and installs the Python packages there (nothing system-wide).
3. Uses the pre-built interface in `frontend/dist`, so Node.js is not required.
4. Offers to download the Whisper speech model (~142 MB) from the official whisper.cpp repository on Hugging Face. If you skip this, it downloads automatically the first time you process a video.

## Starting the app

```bash
./start.sh
```

Or double-click **`ClipGenius AI.command`** in Finder. The app opens at <http://127.0.0.1:8765>. Keep the Terminal window open while you use it, and press `Ctrl+C` to stop.

> The server listens on 127.0.0.1 only and refuses requests from other websites, so nothing on your network can reach it.

## Using it

1. **New video**: drag in one or more videos (each becomes a project; several files are processed one after another as a batch).
   For multi-GB files, use **"Choose video files…"** under *Use it in place*. The original is read where it is and is not copied.
2. **Processing**: a live progress screen walks through: reading the video → extracting audio → analyzing audio → transcribing speech → aligning words to the audio → detecting speaker changes → finding highlights → tracking faces → thumbnails. You can cancel at any time. Failures show the reason and a **Retry** button.
3. **Clips gallery**: clips are ranked by an *estimated* score, with the reasons it was picked. Click a clip to preview its 9:16 crop, select several clips for batch export, add a clip by hand, or **Find clips again** with a different count or length (this reuses the transcript and takes seconds).
4. **Editor**:
   - Drag the purple handles on the waveform timeline (or press `I`/`O` at the playhead) to trim. Edges **snap to word boundaries**, so a word is never cut in half. Red areas are silences that will be cut; blue lines mark likely speaker changes and orange lines likely topic changes.
   - Switch the live preview between **9:16, 1:1 and 16:9**.
   - Pick one of 6 animated caption styles (Bold Pop, Highlight Box, Karaoke, Neon Glow, Minimal, Clean Pro) and a position, then **Customise style**: font (14 system fonts), size, text / spoken-word / keyword / outline colours, outline width, words per caption, exact vertical position, UPPERCASE, keyword highlighting and a readability box. Captions always stay inside the platform safe area (clear of TikTok/Reels/Shorts buttons and descriptions), and long words shrink to fit.
   - **Captions in this clip** lists each caption phrase: click to jump, double-click or press the pencil to rewrite a whole phrase. Double-click a single word in the transcript to fix just that word.
   - **Regenerate captions** transcribes again, optionally with a bigger model or another language, and re-syncs every word (clips and styles are kept).
   - Framing: *Face track*, *Center*, *Manual* (slider) or *Fit* (whole frame over a blurred background).
   - Audio: silence removal (never inside a word, with click-free fades), **Clean cut** or **Zoom cut** (a subtle 8% punch-in on every other segment so cuts look intentional), **Even out loudness** (−16 LUFS), and background music (your own file) with volume and automatic ducking under speech.
   - **Render preview** produces an exact low-resolution render in the chosen format; the live preview beside the player is a close approximation.
5. **Export**: choose 1080×1920 (9:16), 1080×1080 (1:1) or 1920×1080 (16:9), quality, and the folder (native folder picker or typed path). Existing files are never overwritten. Every export appears in **Export history** with *Play*, *Download* (through the browser) and *Show in Finder*.

Projects save automatically. Settings covers the export folder, clip defaults, silence threshold, speech model and language, and the encoder.

## How it works

| Step | What actually happens |
|---|---|
| Speech recognition | [whisper.cpp](https://github.com/ggerganov/whisper.cpp) runs Whisper locally on the Mac's GPU (Metal) with DTW token timestamps. Audio is transcribed in roughly 10-minute chunks, cut at silences, so memory stays flat for long videos. English uses the more accurate `.en` model automatically. |
| Caption sync | Whisper's word times run 0.1–0.25 s late. Each word is snapped to the real voice onset in the audio and ends where the voice stops (`alignment.py`). On test speech with known timing, onsets matched to within one 50 ms frame. |
| Speaker & topic changes | Speaker changes: pitch and MFCC "voice fingerprints" per 0.5 s, compared before/after each point (`segments.py`). In tests it found all 11 voice switches in a 4-voice conversation and none in a single voice. Topic changes: TextTiling over the transcript's vocabulary. Clips get a bonus for starting at a natural break and for staying on one topic. |
| Highlight detection | A transparent scoring model in `backend/clipgenius/highlights.py`. Candidate clips start and end on sentence boundaries and are scored on: opening hook (questions, bold claims, numbers), vocal energy and dynamics relative to the speaker's own average, speaking pace, emotional/high-engagement words and laughter, informative cues, completeness, minus dead air. The best non-overlapping clips are kept. Videos with no speech fall back to audio energy alone. |
| "Viral potential" score | That same score on a 0–100 scale. **It is a heuristic estimate, not a prediction**, and the UI says so wherever it appears. |
| Face tracking | Frames are streamed from FFmpeg at 2 fps and 480 px wide and scanned with OpenCV's built-in face detectors. A "virtual camera" holds still while the face stays in a dead zone and glides when it moves, and the path becomes an FFmpeg crop expression. If no face is found, the crop is centred. |
| Silence removal | A loudness envelope (50 ms frames) finds pauses longer than your threshold. Cuts are pushed out of any spoken word, aligned to the video frame grid so audio and video stay in sync, and each cut gets 12 ms audio fades so there are no clicks. Captions are re-timed to match. |
| Audio levels | FFmpeg `loudnorm` brings speech to −16 LUFS (true peak −1.5 dB) so every clip plays at a consistent volume. |
| Captions | Phrases break at sentence ends, commas, pauses and a character limit (no orphaned one-word endings). Keywords (numbers, money, names, strong words) can be highlighted. Non-Latin scripts fall back to Arial Unicode automatically. Rendered with Pillow as transparent PNG frames (with pop and fade animation frames) and overlaid by FFmpeg in the same pass. This works with any FFmpeg build; libass is not needed. |
| Rendering | One FFmpeg pass per clip: seek → 30 fps → silence cuts → crop/scale → captions → music mix → H.264/AAC MP4. Uses Apple's hardware encoder (VideoToolbox), with automatic fallback to x264. Files are written under a temporary name and renamed only on success. |

**Large files**: uploads are streamed straight to disk. Video is only ever streamed through FFmpeg, and audio analysis reads the WAV one second at a time. Measured on the MacBook Neo (A18 Pro, 8 GB) with a **60-minute** 720p video: full analysis took **2 min 14 s**, exporting a 1080×1920 captioned clip took **7 s**, the app's Python process peaked at **125 MB** of RAM, and the largest helper process (whisper.cpp with the base model) peaked at **513 MB**.

**Your originals are safe**: source videos are opened read-only, outputs can never target the source path, and deleting a project never touches a file you imported "in place". Uploaded copies live in the project folder.

## Where files live

| What | Where |
|---|---|
| Projects, transcripts, thumbnails, uploaded copies | `~/ClipGenius/projects/` |
| Speech models | `~/ClipGenius/models/` |
| Music you add | `~/ClipGenius/music/` |
| Settings, export history | `~/ClipGenius/settings.json`, `export_history.json` |
| Exported videos | `~/Movies/ClipGenius Exports/` by default (change in Settings or the export dialog) |

Set `CLIPGENIUS_HOME=/some/folder` before `./start.sh` to keep app data elsewhere.

## Testing

```bash
cd backend
.venv/bin/pip install -r requirements-dev.txt
PYTHONPATH=. .venv/bin/python -m pytest tests
```

The suite (69 tests) uses a throwaway data folder. It includes unit tests (silence cutting and re-timing, frame alignment, camera path smoothing, FFmpeg crop expression, highlight ranking, caption timing for every template, Whisper output parsing, settings validation), API tests (local-only Host check, corrupt files fail gracefully and are left untouched, cancelling queued and running jobs, crash isolation, path traversal), and **end-to-end tests** that synthesize a real talking video with macOS `say` and then transcribe, find clips, export 9:16 with captions, silence removal and music, export 16:9 as a batch, trim, render a preview, regenerate clips, check HTTP range streaming, and process a silent AVI that needs a browser preview copy. Upgrade tests cover word alignment, DTW parsing, speaker and topic detection, word-safe cuts and snapping, caption style validation, safe-area bounds in all three formats, keyword marks, non-Latin fonts, a square export with styled captions and zoom cuts (checking dimensions, A/V sync and loudness), phrase editing, regenerating captions, and downloads.

To include the face-tracking end-to-end test, point it at any photo with a clear frontal face:
`CLIPGENIUS_TEST_FACE=/path/to/face.jpg PYTHONPATH=. .venv/bin/python -m pytest tests`

## Known limitations (honest list)

- **No large language model.** "AI" here means local Whisper speech recognition, classic computer-vision face detection and a transparent scoring heuristic. It is good at finding hooky, energetic, self-contained moments. It does not *understand* jokes or story arcs the way an LLM would.
- **The viral score is an estimate** from speech and audio signals. It cannot know how a platform's algorithm or audience will react.
- **Face tracking** uses OpenCV Haar cascades. They work best on reasonably lit, roughly frontal faces. With several people it follows the largest, most stable face, not necessarily whoever is talking. You can always switch a clip to Center or Manual framing.
- **Automated tests used synthetic footage** (computer speech, a still face photo). It has not yet been run against a wide variety of real-world recordings, so expect to tune the silence threshold for noisy audio.
- **One clip range per clip.** The timeline trims start and end, and silence removal cuts pauses automatically, but you cannot hand-splice several separate segments into one clip.
- **The live preview in the editor is approximate** (crop and captions drawn in the browser; zoom cuts only show in *Render preview*). *Render preview* shows the exact output.
- **Speaker detection is an estimate** from pitch and voice timbre. It reliably catches switches between clearly different voices, but can miss two similar-sounding speakers. There is no full diarization (it doesn't label *who* is speaking).
- **Topic detection** compares vocabulary, so it works best when topics use different words. It doesn't understand meaning.
- **Regenerating captions replaces manual caption edits** (the dialog says so).
- **Native file and folder pickers** are macOS dialogs launched by the server (AppleScript). They are not covered by the automated tests; typing a path works everywhere and is tested.
- **Jobs run one at a time**, deliberately, to keep an 8 GB Mac responsive. Batch work queues up.
- **Background music** is your own audio files only (no bundled library). Use music you have the rights to.

## Development

```bash
# terminal 1: API server with your normal data folder
cd backend && PYTHONPATH=. .venv/bin/python -m clipgenius --no-browser
# terminal 2: interface with hot reload at http://localhost:5173
cd frontend && npm install && npm run dev
```

`npm run build` regenerates `frontend/dist`, which is what `start.sh` serves.

Project layout:

```
backend/clipgenius/
  app.py          HTTP API + static files
  pipeline.py     one-click analysis pipeline
  transcribe.py   whisper.cpp wrapper, chunking, model download
  highlights.py   clip candidates + estimated score
  faces.py        face detection + smooth virtual camera
  captions.py     animated caption templates (Pillow)
  render.py       FFmpeg filtergraph, silence cuts, export
  media.py        ffprobe, audio extraction, loudness, silence detection
  jobs.py         sequential job queue with progress + cancel
  store.py        JSON project storage, export history
frontend/src/     React interface (pages/, components/)
```

## License

MIT for this project's code. FFmpeg, whisper.cpp, Whisper models, OpenCV, React and the other dependencies keep their own open-source licenses.
