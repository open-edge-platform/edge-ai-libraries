// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { BestFrameInfo } from '../../redux/search/search';

/** How far (seconds) playback may drift from the peak frame before the box hides. */
export const PEAK_TOLERANCE_S = 0.25;

/** A detector box is in native pixels; allow this much rounding slack before rejecting it. */
const BOX_SLACK_PX = 2;

export type Box = [number, number, number, number];

/** What matched for a hit: a detected object (with its box) or the whole frame. */
export type ResultDetection =
  | { kind: 'object'; peakTime: number; box: Box; label: string; confidence: number | null }
  | { kind: 'scene'; peakTime: number };

export interface Rect {
  left: number;
  top: number;
  width: number;
  height: number;
}

const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);

/** Detector class names are identifiers (`wine_glass`); show them as words. */
export const formatDetectionLabel = (label: string | null | undefined): string =>
  (label ?? '').replace(/[_-]+/g, ' ').trim();

/** The vector store keeps `crop_bbox` as `"x1,y1,x2,y2"`; accept that or a number array. */
const parseBox = (raw: BestFrameInfo['crop_bbox']): number[] | null => {
  if (Array.isArray(raw)) return raw;
  if (typeof raw !== 'string' || !raw.trim()) return null;
  return raw.split(',').map((part) => (part.trim() === '' ? NaN : Number(part)));
};

/** Reads the peak-frame match from a hit, or null when the hit carries no peak frame. */
export const resultDetection = (info: BestFrameInfo | undefined | null): ResultDetection | null => {
  if (!info || !finite(info.timestamp) || info.timestamp < 0) return null;
  const peakTime = info.timestamp;
  const box = parseBox(info.crop_bbox);
  if (info.is_detected_crop && box && box.length === 4 && box.every(finite)) {
    const [x1, y1, x2, y2] = box;
    if (x2 > x1 && y2 > y1 && x1 >= 0 && y1 >= 0) {
      return {
        kind: 'object',
        peakTime,
        box: [x1, y1, x2, y2],
        label: formatDetectionLabel(info.detected_label),
        confidence: finite(info.detection_confidence) ? info.detection_confidence : null,
      };
    }
  }
  return { kind: 'scene', peakTime };
};

/**
 * Maps a native-pixel box onto the rendered `<video>` element.
 *
 * Accounts for `object-fit` letterboxing (`contain`) or cropping (`cover`) and
 * clips to the element. Returns null when the box does not fit the video's
 * native size (for example a rotated or re-encoded file), so a misplaced box is
 * never drawn.
 */
export const projectBox = (
  box: Box,
  natural: { width: number; height: number },
  element: { width: number; height: number },
  fit: 'contain' | 'cover' = 'contain',
): Rect | null => {
  const { width: nw, height: nh } = natural;
  const { width: ew, height: eh } = element;
  if (!(nw > 0 && nh > 0 && ew > 0 && eh > 0)) return null;
  const [x1, y1, x2, y2] = box;
  if (x2 > nw + BOX_SLACK_PX || y2 > nh + BOX_SLACK_PX) return null;

  const scale = fit === 'cover' ? Math.max(ew / nw, eh / nh) : Math.min(ew / nw, eh / nh);
  const offsetX = (ew - nw * scale) / 2;
  const offsetY = (eh - nh * scale) / 2;
  const left = Math.max(0, offsetX + x1 * scale);
  const top = Math.max(0, offsetY + y1 * scale);
  const right = Math.min(ew, offsetX + Math.min(x2, nw) * scale);
  const bottom = Math.min(eh, offsetY + Math.min(y2, nh) * scale);
  if (right - left < 1 || bottom - top < 1) return null;
  return { left, top, width: right - left, height: bottom - top };
};
