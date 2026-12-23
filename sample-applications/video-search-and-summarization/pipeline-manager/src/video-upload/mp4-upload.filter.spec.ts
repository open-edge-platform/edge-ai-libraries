// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { UnsupportedMediaTypeException } from '@nestjs/common';
import { MP4_UPLOAD_ERROR, mp4FileFilter } from './mp4-upload.filter';

function filter(originalname: string, mimetype: string) {
  const callback = jest.fn();
  mp4FileFilter(
    {},
    { originalname, mimetype } as Express.Multer.File,
    callback,
  );
  return callback.mock.calls[0] as [Error | null, boolean];
}

describe('mp4FileFilter', () => {
  it.each([
    ['clip.mp4', 'video/mp4'],
    ['CLIP.MP4', 'video/mp4'],
    ['clip.mp4', 'application/mp4'],
    ['clip.mp4', 'application/octet-stream'],
  ])('accepts %s sent as %s', (name, mime) => {
    expect(filter(name, mime)).toEqual([null, true]);
  });

  it.each([
    ['clip.mov', 'video/quicktime'],
    ['clip.mkv', 'video/x-matroska'],
    ['clip.avi', 'application/octet-stream'],
    ['clip', 'video/mp4'],
    ['clip.mp4.exe', 'application/octet-stream'],
    ['clip.mp4', 'video/webm'],
    ['clip.mp4', 'image/png'],
  ])('rejects %s sent as %s with 415', (name, mime) => {
    const [error, accepted] = filter(name, mime);
    expect(accepted).toBe(false);
    expect(error).toBeInstanceOf(UnsupportedMediaTypeException);
    expect(error?.message).toBe(MP4_UPLOAD_ERROR);
  });
});
