// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { execFileSync } from 'child_process';
import * as fs from 'fs';
import * as path from 'path';

// Downloads the open-source ParkingVideo.mp4 and builds the shared 60-second clip (video + audio) once per run.
// Also downloads the audio-bearing trailer used by the headphone (audio transcript) tests.
const SOURCE_URL =
  'https://github.com/open-edge-platform/edge-ai-resources/raw/main/videos/ParkingVideo.mp4';
const AUDIO_VIDEO_URL = 'https://repositories.intel.com/media/WAR_TRAILER_HiQ_10_withAudio.mp4';

function download(url: string, dest: string): void {
  if (fs.existsSync(dest) && fs.statSync(dest).size > 0) return;
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  const partial = `${dest}.part`;
  try {
    // curl honors the http(s)_proxy environment, unlike Node's fetch.
    execFileSync('curl', ['-fsSL', '--retry', '3', '-o', partial, url], { stdio: 'pipe', timeout: 600000 });
  } catch (err) {
    throw new Error(`global-setup: could not download ${url}: ${(err as Error).message}`);
  }
  fs.renameSync(partial, dest);
}

export default async function globalSetup(): Promise<void> {
  const dir = path.join(__dirname, 'fixtures/files');
  download(AUDIO_VIDEO_URL, path.join(dir, 'war-trailer-audio.mp4'));
  const source = path.join(dir, 'ParkingVideo.mp4');
  const clip = path.join(dir, 'parking-60s.mp4');
  if (fs.existsSync(clip)) return;
  download(SOURCE_URL, source);
  try {
    execFileSync('ffmpeg', [
      '-y', '-v', 'error', '-stream_loop', '-1', '-i', source, '-t', '60',
      '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
      '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', clip,
    ], { stdio: 'pipe', timeout: 300000 });
  } catch (err) {
    throw new Error(`global-setup: ffmpeg could not build ${clip} from ${source}: ${(err as Error).message}`);
  }
}
