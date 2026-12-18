// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  acceptedImageFormats,
  plainAcceptedImageFormats,
  MAX_IMAGE_SIZE_MB,
  IMAGE_SEARCH_MAX_DIMENSION,
} from './constant';

/**
 * Validate and downscale a user-selected query image to a bounded base64 data URL.
 * Rejects with an i18n key when the file fails a validation check.
 */
export const processImageFile = (file: File): Promise<string> =>
  new Promise((resolve, reject) => {
    const extension = `.${file.name.split('.').pop()?.toLowerCase() ?? ''}`;
    if (!acceptedImageFormats.includes(file.type) || !plainAcceptedImageFormats.includes(extension)) {
      reject('searchImageInvalidType');
      return;
    }

    if (file.size > MAX_IMAGE_SIZE_MB * 1024 * 1024) {
      reject('searchImageTooLarge');
      return;
    }

    const objectUrl = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(objectUrl);
      try {
        const scale = Math.min(1, IMAGE_SEARCH_MAX_DIMENSION / Math.max(img.width, img.height));
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(img.width * scale));
        canvas.height = Math.max(1, Math.round(img.height * scale));
        const ctx = canvas.getContext('2d');
        if (!ctx) {
          reject('searchImageDecodeError');
          return;
        }
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
        resolve(canvas.toDataURL('image/jpeg', 0.9));
      } catch {
        reject('searchImageDecodeError');
      }
    };
    img.onerror = () => {
      URL.revokeObjectURL(objectUrl);
      reject('searchImageDecodeError');
    };
    img.src = objectUrl;
  });
