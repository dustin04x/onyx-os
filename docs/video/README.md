# BAREMETAL: ONYX — Explainer Video

This directory contains the written plan/script and final deliverables for the
silent YouTube-style explainer video about **BAREMETAL: ONYX**.

## Deliverables

- `docs/video/onyx-explained.mp4` — 1920×1080, 30 fps, H.264 (`yuv420p`,
  faststart), exactly 9600 frames / 5:20, with **zero audio streams**.
- `docs/video/thumbnail.png` — 1920×1080 thumbnail still for the video upload.
- `docs/video/PROMPT.md` — the production prompt / visual brief.
- `docs/video/SCRIPT.md` — scene-by-scene on-screen copy, timings, and voiceover
  guide for the uploader.

The video is **silent by design**: there is no audio track, no music, no
sound effects, and no `.srt`/`.vtt` subtitle file. The uploader records their own
voiceover and adds their own subtitles afterward. The lower ~14% of every frame
is intentionally kept visually clear so uploaded subtitles never collide with
labels or diagram content.

## Render the final video

Remotion source lives in `video/`. From the `video/` directory:

```bash
cd video
npx remotion render src/index.ts OnyxExplained ../docs/video/onyx-explained.mp4
```

`video/remotion.config.ts` already sets the output to PNG frames, `yuv420p`,
H.264, muted (no audio track), and overwrite-on-render. It also selects a local
Playwright Chromium when present, otherwise Remotion's managed browser.

`npm run render` from `video/` runs the same render to the same output path. The
output must be verified with the `ffprobe` check below.

## Regenerate the real terminal footage

The terminal footage is captured from real `make` / QEMU runs using VHS tapes in
`video/tapes/`. The environment sets `NO_COLOR=1` and `TERM=dumb`, so clear those
and enable truecolor when running VHS. From the repository root:

```bash
env -u NO_COLOR COLORTERM=truecolor TERM=xterm-256color vhs video/tapes/build.tape
env -u NO_COLOR COLORTERM=truecolor TERM=xterm-256color vhs video/tapes/boot.tape
env -u NO_COLOR COLORTERM=truecolor TERM=xterm-256color vhs video/tapes/debugger.tape
```

The tapes write to `video-assets/` (relative to the repository root):

- `video-assets/build.mp4` — real `make clean && make iso` (~6.6s)
- `video-assets/boot.mp4` — real `make run-serial` (~12.3s; QEMU runs under
  `timeout` writing `build/logs/serial.log`, then the bounded run prints that
  log; a timeout is expected because the kernel loops forever)
- `video-assets/debugger.mp4` — real `make debug` session (~19.8s: attach,
  `m` + `workload_loop`, `t`, `s`, `s`, `c`, `p`, `q`)

Copy the captures into the Remotion public assets:

```bash
cp video-assets/build.mp4 video-assets/boot.mp4 video-assets/debugger.mp4 video/public/assets/
```

Tape prerequisites: VHS, a fish shell, the Fira Code Nerd Font, QEMU, and a
built `build/onyx.iso` (the build tape produces it; run `make iso` before the
boot/debugger tapes if re-recording them alone).

## Regenerate stills and preview

Preview the composition live in Remotion Studio:

```bash
cd video
npx remotion studio src/index.ts
```

Render representative stills for review (frames are examples; pick the frame
you want from the composition):

```bash
cd video
npx remotion still src/index.ts OnyxExplained out/still-scene1.png --frame=180
npx remotion still src/index.ts OnyxExplained ../docs/video/thumbnail.png --frame=180
```

The thumbnail is a 1920×1080 still rendered from the composition. Keep the
lower ~14% clear in the thumbnail as well.

## Verify the render is silent and correctly encoded

Check streams, dimensions, frame rate, pixel format, and duration:

```bash
ffprobe -v error \
  -show_entries stream=index,codec_type,codec_name,width,height,r_frame_rate,pix_fmt \
  -show_entries format=duration \
  -of json docs/video/onyx-explained.mp4
```

Expected: exactly one `video` stream (`h264`, `1920x1080`, `30/1`, `yuv420p`),
duration `320.000000` seconds (9600 frames at 30 fps), and **no `audio` stream**.

Hard-check that there are zero audio streams:

```bash
test -z "$(ffprobe -v error -select_streams a -show_entries stream=index -of csv=p=0 docs/video/onyx-explained.mp4)" \
  && echo "silent: zero audio streams"
```

If the command exits non-zero, the file contains an audio stream and is not a
valid silent deliverable.

## Files

- `docs/video/onyx-explained.mp4` — final silent video deliverable
- `docs/video/thumbnail.png` — video thumbnail still
- `docs/video/PROMPT.md` — production prompt and visual brief
- `docs/video/SCRIPT.md` — on-screen copy, scene timings, voiceover guide
- `docs/video/README.md` — this file
- `video/` — Remotion project (`package.json`, `remotion.config.ts`,
  `tsconfig.json`, `src/`, `public/assets/` fonts + footage copies,
  `tapes/`; `node_modules/` is gitignored)
- `video/tapes/build.tape` — VHS capture of `make clean && make iso`
- `video/tapes/boot.tape` — VHS capture of `make run-serial`
- `video/tapes/debugger.tape` — VHS capture of `make debug` TUI session
- `video-assets/build.mp4` — raw VHS capture (build)
- `video-assets/boot.mp4` — raw VHS capture (boot)
- `video-assets/debugger.mp4` — raw VHS capture (debugger)
