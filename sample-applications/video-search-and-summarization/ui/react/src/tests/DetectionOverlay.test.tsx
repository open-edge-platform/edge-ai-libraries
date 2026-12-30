// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { I18nextProvider } from 'react-i18next';
import { Provider } from 'react-redux';
import i18n from '../utils/i18n';
import { VideoTile } from '../redux/search/VideoTile';
import { BestFrameInfo } from '../redux/search/search';
import { projectBox, resultDetection } from '../components/Search/detection';
import { createSearchQuery, createSearchResult, createSearchState, createTestStore, createUiState } from './testUtils';

const PERSON: BestFrameInfo = {
  timestamp: 8,
  is_detected_crop: true,
  crop_bbox: '480,270,960,810',
  detected_label: 'wine_glass',
  detection_confidence: 0.934,
};

describe('resultDetection', () => {
  it('reads a detected object with a readable label', () => {
    expect(resultDetection(PERSON)).toEqual({
      kind: 'object',
      peakTime: 8,
      box: [480, 270, 960, 810],
      label: 'wine glass',
      confidence: 0.934,
    });
  });

  it('accepts a box given as numbers', () => {
    expect(resultDetection({ ...PERSON, crop_bbox: [480, 270, 960, 810] })?.kind).toBe('object');
  });

  it('treats full frames and malformed boxes as a scene match', () => {
    expect(resultDetection({ timestamp: 3, is_detected_crop: false })).toEqual({ kind: 'scene', peakTime: 3 });
    expect(resultDetection({ ...PERSON, crop_bbox: [10, 10, 5, 20] })?.kind).toBe('scene');
    expect(resultDetection({ ...PERSON, crop_bbox: [1, 2, 3] })?.kind).toBe('scene');
    expect(resultDetection({ ...PERSON, crop_bbox: '1,2,,4' })?.kind).toBe('scene');
    expect(resultDetection({ ...PERSON, crop_bbox: 'a,b,c,d' })?.kind).toBe('scene');
  });

  it('has nothing to show without a peak frame', () => {
    expect(resultDetection(undefined)).toBeNull();
    expect(resultDetection({ is_detected_crop: true, crop_bbox: [0, 0, 1, 1] })).toBeNull();
  });
});

describe('projectBox', () => {
  const natural = { width: 1920, height: 1080 };

  it('maps onto a letterboxed (contain) player', () => {
    // 16:9 video in a 400x400 box: scale 400/1920, 87.5px bars top and bottom.
    const rect = projectBox([480, 270, 960, 810], natural, { width: 400, height: 400 }, 'contain')!;
    expect(rect.left).toBeCloseTo(100);
    expect(rect.top).toBeCloseTo(143.75);
    expect(rect.width).toBeCloseTo(100);
    expect(rect.height).toBeCloseTo(112.5);
  });

  it('maps onto a cropped (cover) player and clips to it', () => {
    // 16:9 video covering 200x200: scale 200/1080, sides cropped by ~77.8px.
    const rect = projectBox([0, 0, 960, 1080], natural, { width: 200, height: 200 }, 'cover')!;
    expect(rect.left).toBe(0);
    expect(rect.top).toBe(0);
    expect(rect.width).toBeCloseTo(960 * (200 / 1080) - (1920 * (200 / 1080) - 200) / 2);
    expect(rect.height).toBeCloseTo(200);
  });

  it('refuses a box that does not fit the video', () => {
    expect(projectBox([0, 0, 2000, 100], natural, { width: 400, height: 225 })).toBeNull();
    expect(projectBox([0, 0, 10, 10], { width: 0, height: 0 }, { width: 400, height: 225 })).toBeNull();
  });
});

describe('Detection overlay on a result tile', () => {
  const renderTile = (bestFrame: BestFrameInfo, showDetections = true) => {
    const store = createTestStore({
      ui: createUiState({ showDetections }),
      search: createSearchState({
        searchQueries: [
          createSearchQuery({
            queryId: 'q1',
            results: [createSearchResult({ metadata: { timestamp: 8, best_frame_info: bestFrame } })],
          }),
        ],
        selectedQuery: 'q1',
      }),
    });
    const view = render(
      <Provider store={store}>
        <I18nextProvider i18n={i18n}>
          <VideoTile resultIndex={0} />
        </I18nextProvider>
      </Provider>,
    );
    const video = view.container.querySelector('video')!;
    let time = 0;
    Object.defineProperties(video, {
      videoWidth: { value: 1920 },
      videoHeight: { value: 1080 },
      clientWidth: { value: 320 },
      clientHeight: { value: 180 },
      currentTime: { get: () => time, set: (value: number) => (time = value) },
    });
    video.pause = vi.fn();
    const playTo = (seconds: number) =>
      act(() => {
        time = seconds;
        video.dispatchEvent(new Event('timeupdate'));
      });
    return { ...view, video, playTo };
  };

  it('outlines the matched object only while the peak frame is on screen', () => {
    const { video, playTo } = renderTile(PERSON);
    playTo(8);

    const box = screen.getByTestId('detection-box');
    expect(box).toHaveClass('is-visible');
    expect(box).toHaveStyle({ left: '80px', top: '45px', width: '80px', height: '90px' });
    expect(screen.getByTestId('detection-chip')).toHaveTextContent('wine glass · 93%');

    playTo(9);
    expect(box).not.toHaveClass('is-visible');

    fireEvent.click(screen.getByRole('button', { name: /Show the matched frame/ }));
    expect(video.pause).toHaveBeenCalled();
    expect(video.currentTime).toBe(8);
  });

  it('labels whole-frame matches without drawing a box', () => {
    const { playTo } = renderTile({ timestamp: 8, is_detected_crop: false });
    playTo(8);
    expect(screen.queryByTestId('detection-box')).toBeNull();
    expect(screen.getByTestId('detection-chip')).toHaveTextContent('Scene match');
  });

  it.each([
    { frame: PERSON, showDetections: true, label: 'Full screen with highlight' },
    { frame: { timestamp: 8, is_detected_crop: false }, showDetections: true, label: 'Full screen' },
    { frame: PERSON, showDetections: false, label: 'Full screen' },
  ])(
    'takes the result wrapper fullscreen with "$label" (detections: $showDetections)',
    ({ frame, showDetections, label }) => {
      Object.defineProperty(document, 'fullscreenEnabled', { configurable: true, value: true });
      let fullscreenElement: Element | null = null;
      Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => fullscreenElement });
      try {
        const { video } = renderTile(frame, showDetections);
        const host = video.parentElement!;
        expect(video).toHaveAttribute('controlslist', 'nofullscreen');
        host.requestFullscreen = vi.fn(() => Promise.resolve());

        fireEvent.click(screen.getByRole('button', { name: label }));
        expect(host.requestFullscreen).toHaveBeenCalledTimes(1);
        fireEvent.doubleClick(video);
        expect(host.requestFullscreen).toHaveBeenCalledTimes(2);

        act(() => {
          fullscreenElement = host;
          document.dispatchEvent(new Event('fullscreenchange'));
        });
        expect(screen.getByRole('button', { name: 'Exit full screen' })).toHaveAttribute('aria-pressed', 'true');
        fireEvent.click(video);
        expect(document.fullscreenElement).toBe(host);
        expect(host.requestFullscreen).toHaveBeenCalledTimes(2);
      } finally {
        delete (document as { fullscreenEnabled?: boolean }).fullscreenEnabled;
        delete (document as { fullscreenElement?: Element | null }).fullscreenElement;
      }
    },
  );

  it('shows nothing when detections are turned off', () => {
    const { playTo } = renderTile(PERSON, false);
    playTo(8);
    expect(screen.queryByTestId('detection-box')).toBeNull();
    expect(screen.queryByTestId('detection-chip')).toBeNull();
  });
});
