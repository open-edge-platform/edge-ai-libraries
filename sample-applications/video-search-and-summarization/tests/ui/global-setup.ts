// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import { execFileSync } from 'child_process';
import * as fs from 'fs';
import * as path from 'path';

// Builds the shared 60-second clip (video + audio) from car-detection.mp4 once per run.
export default async function globalSetup(): Promise<void> {
  const dir = path.join(__dirname, 'fixtures/files');
  const source = path.join(dir, 'car-detection.mp4');
  const clip = path.join(dir, 'car-detection-60s.mp4');
  if (fs.existsSync(clip)) return;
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
