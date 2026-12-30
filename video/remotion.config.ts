import fs from 'node:fs';
import {Config} from '@remotion/cli/config';

// PNG frames preserve full color depth; combined with yuv420p this avoids the
// full-range yuvj420p output that JPEG frames produce.
Config.setVideoImageFormat('png');
Config.setPixelFormat('yuv420p');
Config.setCodec('h264');
// The explainer is intentionally silent: no audio stream at all.
Config.setMuted(true);
Config.setOverwriteOutput(true);

// Prefer an explicitly supplied browser, then the local Playwright Chromium if
// present. Otherwise fall back to Remotion's managed browser.
const browserExecutable =
  process.env.REMOTION_BROWSER_EXECUTABLE ||
  '/home/dustin/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';

if (fs.existsSync(browserExecutable)) {
  Config.setBrowserExecutable(browserExecutable);
}
