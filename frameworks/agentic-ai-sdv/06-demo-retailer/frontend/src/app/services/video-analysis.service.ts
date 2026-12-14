// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

import { HttpClient } from '@angular/common/http';
import { Injectable } from '@angular/core';
import { firstValueFrom } from 'rxjs';

export interface VideoFrameAnalysis {
  tableId: string;
  timestamp: string;
  brightness: number;
  contrast: number;
  dominantColor: 'warm' | 'cool' | 'neutral';
  motion: 'low' | 'medium' | 'high';
  summary: string;
}

interface VideoMonitorMeta {
  hasCustomVideo: boolean;
  originalName?: string;
  url?: string;
}

@Injectable({ providedIn: 'root' })
export class VideoAnalysisService {
  private readonly defaultVideoUrl = 'assets/cafe-cctv.mp4';
  private readonly uploadUrl = '/api/video-monitor';
  private videoElement?: HTMLVideoElement;
  private captureVideo?: HTMLVideoElement;
  private framePublisher?: ReturnType<typeof setInterval>;
  private peerConnection?: RTCPeerConnection;
  private lastFrameSample?: { r: number; g: number; b: number; brightness: number }[];
  // The uploaded video is stored server-side, so it survives navigation, reloads, and other browsers.
  private customVideoUrl?: string;
  private customVideoName?: string;

  get streamUrl(): string | undefined {
    return this.customVideoUrl;
  }

  constructor(private readonly http: HttpClient) {}

  get uploadedVideoName(): string | undefined {
    return this.customVideoName;
  }

  /** Fetches whatever video is currently stored on the backend, if any, and applies it to the active video element. */
  async loadStoredVideo(): Promise<void> {
    try {
      const meta = await firstValueFrom(this.http.get<VideoMonitorMeta>(`${this.uploadUrl}/meta`));
      if (meta.hasCustomVideo && meta.url) {
        this.customVideoUrl = meta.url;
        this.customVideoName = meta.originalName;
        if (this.videoElement) {
          this.videoElement.src = meta.url;
          this.videoElement.load();
          this.videoElement.play().catch(() => undefined);
        }
      }
    } catch {
      // Backend unreachable: keep playing the default video.
    }
  }

  async uploadVideo(file: File): Promise<string> {
    const meta = await firstValueFrom(
      this.http.post<VideoMonitorMeta>(this.uploadUrl, file, {
        headers: {
          'Content-Type': file.type || 'video/mp4',
          'X-File-Name': encodeURIComponent(file.name),
        },
      })
    );

    if (!meta.url) {
      throw new Error('Upload did not return a video URL');
    }

    this.customVideoUrl = meta.url;
    this.customVideoName = meta.originalName;
    return meta.url;
  }

  async setStreamUrl(url: string): Promise<void> {
    this.customVideoUrl = url;
    this.customVideoName = url;
    const captureVideo = this.ensureCaptureVideo();

    captureVideo.loop = false;

    if (/^https?:\/\//i.test(url)) {
      await this.connectWebRtc(this.toWhepUrl(url));
      return;
    }

    this.closePeerConnection();
    captureVideo.src = url;
    captureVideo.load();
    captureVideo.play().catch(() => undefined);
    this.attachVideoElement();
  }

  initVideo(video: HTMLVideoElement): void {
    this.videoElement = video;
    const captureVideo = this.ensureCaptureVideo();
    const storedStreamUrl = this.customVideoUrl;
    if (!storedStreamUrl) {
      captureVideo.src = this.defaultVideoUrl;
      captureVideo.loop = true;
      captureVideo.load();
      captureVideo.play().catch(() => undefined);
    } else if (/^https?:\/\//i.test(storedStreamUrl)) {
      this.connectWebRtc(this.toWhepUrl(storedStreamUrl)).catch(() => undefined);
    } else if (!captureVideo.src) {
      captureVideo.src = storedStreamUrl;
      captureVideo.load();
      captureVideo.play().catch(() => undefined);
    }
    this.attachVideoElement();
    if (!this.framePublisher) {
      this.publishCurrentFrame();
      this.framePublisher = setInterval(() => this.publishCurrentFrame(), 1000);
    }
  }

  detachVideo(): void {
    if (this.videoElement) {
      this.videoElement.pause();
      this.videoElement.src = '';
      this.videoElement.srcObject = null;
    }
    this.videoElement = undefined;
  }

  private async connectWebRtc(whepUrl: string): Promise<void> {
    const captureVideo = this.ensureCaptureVideo();
    if (!('RTCPeerConnection' in window)) {
      throw new Error('WebRTC is not supported by this browser');
    }

    this.closePeerConnection();
    const peerConnection = new RTCPeerConnection();
    this.peerConnection = peerConnection;
    peerConnection.addTransceiver('video', { direction: 'recvonly' });
    peerConnection.addTransceiver('audio', { direction: 'recvonly' });
    peerConnection.ontrack = (event) => {
      if (event.streams[0]) {
        captureVideo.srcObject = event.streams[0];
        captureVideo.play().catch(() => undefined);
        this.attachVideoElement();
      }
    };

    try {
      const offer = await peerConnection.createOffer();
      await peerConnection.setLocalDescription(offer);
      await this.waitForIceGathering(peerConnection);

      const response = await fetch(whepUrl, {
        method: 'POST',
        headers: {
          Accept: 'application/sdp',
          'Content-Type': 'application/sdp',
        },
        body: peerConnection.localDescription?.sdp,
      });
      if (!response.ok) {
        throw new Error(`WebRTC connection failed: HTTP ${response.status}`);
      }

      await peerConnection.setRemoteDescription({
        type: 'answer',
        sdp: await response.text(),
      });
    } catch (error) {
      this.closePeerConnection();
      throw error;
    }
  }

  private toWhepUrl(url: string): string {
    const normalized = url.replace(/\/+$/, '');
    if (/\/whep$/i.test(normalized)) return normalized;
    if (/\/webrtc$/i.test(normalized)) return `${normalized}/whep`;
    return `${normalized}/whep`;
  }

  private waitForIceGathering(peerConnection: RTCPeerConnection): Promise<void> {
    if (peerConnection.iceGatheringState === 'complete') return Promise.resolve();
    return new Promise((resolve) => {
      const onStateChange = (): void => {
        if (peerConnection.iceGatheringState === 'complete') {
          peerConnection.removeEventListener('icegatheringstatechange', onStateChange);
          resolve();
        }
      };
      peerConnection.addEventListener('icegatheringstatechange', onStateChange);
    });
  }

  private closePeerConnection(): void {
    this.peerConnection?.close();
    this.peerConnection = undefined;
    if (this.captureVideo?.srcObject) {
      this.captureVideo.srcObject = null;
    }
  }

  private ensureCaptureVideo(): HTMLVideoElement {
    if (this.captureVideo) return this.captureVideo;

    const video = document.createElement('video');
    video.muted = true;
    video.autoplay = true;
    video.playsInline = true;
    video.preload = 'auto';
    video.crossOrigin = 'anonymous';
    video.style.position = 'fixed';
    video.style.width = '1px';
    video.style.height = '1px';
    video.style.left = '-2px';
    video.style.top = '-2px';
    video.style.opacity = '0';
    document.body.appendChild(video);
    this.captureVideo = video;
    return video;
  }

  private attachVideoElement(): void {
    if (!this.videoElement || !this.captureVideo) return;
    this.videoElement.muted = true;
    this.videoElement.autoplay = true;
    this.videoElement.playsInline = true;
    this.videoElement.loop = false;
    this.videoElement.srcObject = this.captureVideo.srcObject;
    if (!this.captureVideo.srcObject && this.captureVideo.src) {
      this.videoElement.src = this.captureVideo.src;
      this.videoElement.load();
    }
    this.videoElement.play().catch(() => undefined);
  }

  private async publishCurrentFrame(): Promise<void> {
    const frame = await this.captureFrameForTable('current');
    if (!frame) return;
    try {
      await firstValueFrom(this.http.post(`${this.uploadUrl}/current-frame`, frame, {
        headers: { 'Content-Type': 'image/png' },
      }));
    } catch {
      // The next interval will retry while the monitor is open.
    }
  }

  async captureFrameForTable(tableId: string): Promise<Blob | null> {
    const video = this.captureVideo;
    if (!video) {
      return null;
    }

    if (video.readyState < 2) {
      return null;
    }

    try {
      const canvas = document.createElement('canvas');
      const context = canvas.getContext('2d', { willReadFrequently: true });
      if (!context) {
        return null;
      }

      const width = video.videoWidth || 320;
      const height = video.videoHeight || 180;
      canvas.width = width;
      canvas.height = height;

      context.drawImage(video, 0, 0, width, height);
      return await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/png'));
    } catch {
      return null;
    }
  }

  private calculateStats(imageData: Uint8ClampedArray): {
    brightness: number;
    contrast: number;
    dominantColor: 'warm' | 'cool' | 'neutral';
    motion: 'low' | 'medium' | 'high';
    sample: { r: number; g: number; b: number; brightness: number }[];
  } {
    let brightnessSum = 0;
    let contrastSum = 0;
    let redTotal = 0;
    let greenTotal = 0;
    let blueTotal = 0;
    const sample: { r: number; g: number; b: number; brightness: number }[] = [];
    const step = 24;

    for (let i = 0; i < imageData.length; i += 4 * step) {
      const r = imageData[i];
      const g = imageData[i + 1];
      const b = imageData[i + 2];
      const brightness = (r + g + b) / 3;
      sample.push({ r, g, b, brightness });
      brightnessSum += brightness;

      redTotal += r;
      greenTotal += g;
      blueTotal += b;
    }

    const avgBrightness = sample.length ? brightnessSum / sample.length : 0;

    for (const pixel of sample) {
      contrastSum += Math.abs(pixel.brightness - avgBrightness);
    }

    const avgContrast = sample.length ? contrastSum / sample.length : 0;

    const averageColor = {
      r: sample.length ? redTotal / sample.length : 0,
      g: sample.length ? greenTotal / sample.length : 0,
      b: sample.length ? blueTotal / sample.length : 0,
    };

    const dominantColor = this.classifyDominantColor(averageColor.r, averageColor.g, averageColor.b);
    const motion = this.calculateMotion(sample);

    return {
      brightness: Math.round(avgBrightness),
      contrast: Math.round(avgContrast),
      dominantColor,
      motion,
      sample,
    };
  }

  private classifyDominantColor(r: number, g: number, b: number): 'warm' | 'cool' | 'neutral' {
    const warmth = r - (g + b) / 2;
    if (warmth > 18) return 'warm';
    if (b > r + 12 && b > g + 12) return 'cool';
    return 'neutral';
  }

  private calculateMotion(sample: { r: number; g: number; b: number; brightness: number }[]): 'low' | 'medium' | 'high' {
    if (!this.lastFrameSample || this.lastFrameSample.length === 0) {
      return 'low';
    }

    let movement = 0;
    const length = Math.min(sample.length, this.lastFrameSample.length);

    for (let i = 0; i < length; i++) {
      const current = sample[i];
      const previous = this.lastFrameSample[i];
      movement += Math.abs(current.brightness - previous.brightness);
    }

    const avgMovement = length ? movement / length : 0;
    if (avgMovement > 30) return 'high';
    if (avgMovement > 12) return 'medium';
    return 'low';
  }

  private buildSummary(dominantColor: 'warm' | 'cool' | 'neutral', motion: 'low' | 'medium' | 'high', brightness: number): string {
    const tone = brightness > 180 ? 'bright' : brightness < 80 ? 'dark' : 'balanced';
    const motionText = motion === 'high' ? 'high motion' : motion === 'medium' ? 'moderate motion' : 'low motion';
    const colorText = dominantColor === 'warm' ? 'warm tones' : dominantColor === 'cool' ? 'cool tones' : 'neutral tones';
    return `This frame looks ${tone} with ${colorText} and ${motionText}.`;
  }
}
