// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { UnsupportedMediaTypeException } from '@nestjs/common';
import { extname } from 'path';

export const MP4_UPLOAD_ERROR =
  'Only MP4 video files (.mp4) can be uploaded. Convert the video to MP4, ' +
  'for example with: ffmpeg -i input -movflags +faststart output.mp4';

// application/octet-stream covers clients that send no specific file type.
const ALLOWED_MIME_TYPES = new Set([
  'video/mp4',
  'application/mp4',
  'application/octet-stream',
]);

export function isMp4Upload(
  file: Pick<Express.Multer.File, 'originalname' | 'mimetype'>,
): boolean {
  const extension = extname(file.originalname ?? '').toLowerCase();
  const mimeType = (file.mimetype ?? '').toLowerCase();
  return extension === '.mp4' && ALLOWED_MIME_TYPES.has(mimeType);
}

// Multer fileFilter: rejects non-MP4 uploads before they are written to disk.
export function mp4FileFilter(
  _req: unknown,
  file: Express.Multer.File,
  callback: (error: Error | null, acceptFile: boolean) => void,
): void {
  if (isMp4Upload(file)) {
    callback(null, true);
    return;
  }
  callback(new UnsupportedMediaTypeException(MP4_UPLOAD_ERROR), false);
}
