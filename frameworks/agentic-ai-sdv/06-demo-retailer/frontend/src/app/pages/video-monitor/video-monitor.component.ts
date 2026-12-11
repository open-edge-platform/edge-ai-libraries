// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

import { AfterViewInit, Component, ElementRef, OnDestroy, ViewChild } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { HttpClient } from '@angular/common/http';
import { VideoAnalysisService } from '../../services/video-analysis.service';

interface TableRegion {
  x: number;
  y: number;
  width: number;
  height: number;
}

interface TeachingTable {
  number: number;
  region?: TableRegion;
}

interface TableLayout {
  tables: TeachingTable[];
}

@Component({
    selector: 'app-video-monitor',
    imports: [CommonModule, FormsModule, RouterLink, MatButtonModule, MatCardModule, MatIconModule, MatTooltipModule],
    template: `
    <div class="monitor-page">
      <div class="monitor-header">
        <div>
          <h2><mat-icon>videocam</mat-icon> Live Vision Monitor</h2>
          <p>Teach stable table positions from the current camera frame</p>
        </div>
        <button mat-stroked-button routerLink="/chat">
          <mat-icon>smart_toy</mat-icon> Back to Agent
        </button>
      </div>

      <div class="monitor-content">
        <mat-card class="video-card">
          <div class="video-frame">
            <video #liveVideo muted autoplay playsinline loop (error)="onStreamError()"></video>
            <canvas #teachingCanvas
              *ngIf="isTeaching"
              class="teaching-canvas"
              (pointerdown)="startRegion($event)"
              (pointermove)="drawRegion($event)"
              (pointerup)="finishRegion($event)"
              (pointercancel)="finishRegion($event)"></canvas>
          </div>
          <div class="video-controls">
            <input #streamInput
              class="rtsp-input"
              type="text"
              inputmode="url"
              placeholder="rtsp://... or http://.../cafe/"
              aria-label="RTSP or WebRTC stream URL"
              [(ngModel)]="rtspUrl">
            <button mat-stroked-button type="button" (click)="connectToStream(streamInput)">
              <mat-icon>link</mat-icon> Connect stream
            </button>
            <button mat-flat-button color="primary" type="button" *ngIf="!isTeaching" (click)="startTeaching()">
              <mat-icon>edit</mat-icon> Start teaching
            </button>
            <button mat-stroked-button type="button" *ngIf="isTeaching" (click)="finishTeaching()">
              <mat-icon>check</mat-icon> Done teaching
            </button>
            <span class="video-name" *ngIf="selectedStreamUrl">{{ selectedStreamUrl }}</span>
            <span class="video-error" *ngIf="streamError">{{ streamError }}</span>
          </div>
          <div class="teaching-message" *ngIf="teachingMessage">
            <h3>Table teaching</h3>
            <p>{{ teachingMessage }}</p>
          </div>
        </mat-card>

        <mat-card class="tables-card">
          <div class="tables-heading">
            <h3><mat-icon>table_restaurant</mat-icon> Table teaching</h3>
            <button mat-icon-button matTooltip="Add table" type="button" [disabled]="!isTeaching" (click)="addTable()">
              <mat-icon>add</mat-icon>
            </button>
          </div>
          <div class="table-grid">
            <button *ngFor="let table of tables"
              type="button"
              class="table-cell"
              [class.selected]="teachingTable === table.number"
              [class.taught]="table.region"
              [matTooltip]="table.region ? 'Redraw table ' + table.number : 'Teach table ' + table.number"
              (click)="selectTable(table.number)">
              {{ table.number }}
            </button>
          </div>
          <div class="table-actions" *ngIf="isTeaching && teachingTable">
            <span>Selected: Table {{ teachingTable }}</span>
            <button mat-icon-button matTooltip="Remove selected table" type="button" (click)="removeSelectedTable()">
              <mat-icon>delete</mat-icon>
            </button>
          </div>
        </mat-card>
      </div>
    </div>
  `,
    styles: [`
    :host { display: block; min-height: calc(100vh - 64px); }
    .monitor-page {
      padding: 24px;
      background: var(--bg-primary, #fafafa);
      min-height: calc(100vh - 64px);
    }
    .monitor-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 16px;
      margin-bottom: 20px;
    }
    .monitor-header h2 {
      display: flex;
      align-items: center;
      gap: 8px;
      margin: 0 0 6px;
      color: var(--text-primary, #333);
    }
    .monitor-header p {
      margin: 0;
      color: var(--text-secondary, #666);
      font-size: 0.9em;
    }
    .monitor-content {
      display: grid;
      grid-template-columns: minmax(0, 2fr) minmax(260px, 0.9fr);
      gap: 20px;
      align-items: start;
    }
    .video-card, .tables-card {
      background: var(--bg-secondary, #fff);
      border-radius: 16px;
      min-height: 420px;
    }
    .video-frame {
      position: relative;
      height: 420px;
      background: #000;
      overflow: hidden;
      border-radius: 12px;
    }
    .video-frame video {
      width: 100%;
      height: 100%;
      object-fit: contain;
      display: block;
      background: #000;
    }
    .video-controls {
      display: flex;
      align-items: center;
      gap: 12px;
      margin-top: 16px;
    }
    .rtsp-input {
      flex: 1;
      min-width: 180px;
      padding: 10px 12px;
      border: 1px solid var(--border-color, #c5c5c5);
      border-radius: 4px;
      color: var(--text-primary, #333);
      background: var(--bg-secondary, #fff);
    }
    .video-name {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      color: var(--text-secondary, #666);
      font-size: 0.9em;
    }
    .video-error {
      color: #f44336;
      font-size: 0.9em;
    }
    .teaching-message {
      margin-top: 16px;
      padding: 16px;
      border-radius: 12px;
      background: rgba(25, 118, 210, 0.06);
      border: 1px solid rgba(25, 118, 210, 0.2);
    }
    .teaching-message h3 {
      margin: 0 0 8px;
      color: var(--text-primary, #333);
      font-size: 1em;
    }
    .teaching-message p {
      margin: 0;
      color: var(--text-primary, #333);
      line-height: 1.5;
    }
    .tables-card {
      padding: 18px;
    }
    .tables-heading, .tables-heading h3 {
      display: flex;
      align-items: center;
      gap: 8px;
      color: var(--text-primary, #333);
    }
    .tables-heading { justify-content: space-between; margin-bottom: 16px; }
    .tables-heading h3 { margin: 0; }
    .table-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 8px;
    }
    .table-cell {
      width: 100%;
      aspect-ratio: 1;
      display: flex;
      align-items: center;
      justify-content: center;
      border: none;
      border-radius: 8px;
      color: #fff;
      font-weight: 700;
      cursor: pointer;
      transition: transform 0.15s ease, filter 0.15s ease;
    }
    .table-cell:hover {
      transform: translateY(-1px);
      filter: brightness(1.08);
    }
    .table-cell { background: #607d8b; }
    .table-cell.taught { background: #1976d2; }
    .table-cell.selected { outline: 3px solid #ffb300; outline-offset: 2px; }
    .table-actions {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-top: 16px;
      font-size: 0.8em;
      color: var(--text-secondary, #666);
    }
    .teaching-canvas {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      display: block;
      touch-action: none;
      cursor: crosshair;
    }
    @media (max-width: 920px) {
      .monitor-content {
        grid-template-columns: 1fr;
      }
      .monitor-header {
        flex-direction: column;
        align-items: flex-start;
      }
    }
  `]
})
export class VideoMonitorComponent implements AfterViewInit, OnDestroy {
  @ViewChild('liveVideo') liveVideo!: ElementRef<HTMLVideoElement>;
  private teachingCanvas?: ElementRef<HTMLCanvasElement>;

  @ViewChild('teachingCanvas')
  set teachingCanvasRef(canvas: ElementRef<HTMLCanvasElement> | undefined) {
    this.teachingCanvas = canvas;
    if (canvas && this.isTeaching) {
      requestAnimationFrame(() => this.renderTeachingFrame());
    }
  }

  tables: TeachingTable[] = [];
  isTeaching = false;
  teachingTable?: number;
  teachingMessage = '';
  rtspUrl = '';
  streamError = '';
  private drawingStart?: { x: number; y: number };
  private draftRegion?: { x: number; y: number; width: number; height: number };

  get selectedStreamUrl(): string {
    return this.videoAnalysisService.streamUrl ?? '';
  }

  constructor(
    private readonly videoAnalysisService: VideoAnalysisService,
    private readonly http: HttpClient
  ) {}

  ngAfterViewInit(): void {
    if (this.liveVideo?.nativeElement) {
      this.videoAnalysisService.initVideo(this.liveVideo.nativeElement);
    }
    this.loadTableLayout();
  }

  ngOnDestroy(): void {
    this.videoAnalysisService.detachVideo();
  }

  async connectToStream(input: HTMLInputElement): Promise<void> {
    const url = this.rtspUrl.trim();
    this.streamError = '';
    if (!/^rtsp:\/\//i.test(url) && !/^https?:\/\//i.test(url)) {
      this.streamError = 'Enter an RTSP URL or a WebRTC stream URL beginning with http:// or https://.';
      input.focus();
      return;
    }

    try {
      await this.videoAnalysisService.setStreamUrl(url);
      this.teachingMessage = '';
      this.liveVideo.nativeElement.play().catch(() => undefined);
    } catch (error) {
      this.streamError = error instanceof Error
        ? error.message
        : 'Could not connect to the WebRTC stream.';
    }
  }

  onStreamError(): void {
    this.streamError = 'This browser cannot play RTSP directly. Use a WebRTC WHEP URL or configure an RTSP-to-WebRTC relay.';
  }

  loadTableLayout(): void {
    this.http.get<TableLayout>('/api/video-monitor/table-layout').subscribe({
      next: (layout) => this.tables = layout.tables.sort((a, b) => a.number - b.number),
      error: () => this.teachingMessage = 'Could not load the saved table layout.',
    });
  }

  addTable(): void {
    if (!this.isTeaching) return;
    const usedNumbers = new Set(this.tables.map((table) => table.number));
    let number = 1;
    while (usedNumbers.has(number)) number++;
    this.tables = [...this.tables, { number }];
    this.selectTable(number);
    this.saveTableLayout();
  }

  removeSelectedTable(): void {
    if (!this.teachingTable) return;
    this.tables = this.tables.filter((table) => table.number !== this.teachingTable);
    this.teachingTable = undefined;
    this.drawingStart = undefined;
    this.draftRegion = undefined;
    this.teachingMessage = '';
    this.saveTableLayout();
  }

  selectTable(number: number): void {
    if (!this.isTeaching) {
      this.teachingMessage = 'Start teaching to place or edit table regions.';
      return;
    }
    const video = this.liveVideo?.nativeElement;
    if (!video || video.readyState < 2) {
      this.teachingMessage = 'Wait for the video to load before teaching a table.';
      return;
    }

    this.teachingTable = number;
    this.drawingStart = undefined;
    this.draftRegion = undefined;
    this.teachingMessage = `Draw a box around table ${number} in this frame.`;
    this.renderTeachingFrame();
  }

  startTeaching(): void {
    const video = this.liveVideo?.nativeElement;
    if (!video || video.readyState < 2) {
      this.teachingMessage = 'Wait for the video to load before starting table teaching.';
      return;
    }
    video.pause();
    this.isTeaching = true;
    if (this.tables.length === 0) {
      this.tables = [{ number: 1 }];
      this.saveTableLayout();
    }
    const firstUntaughtTable = this.tables.find((table) => !table.region) || this.tables[0];
    this.teachingTable = firstUntaughtTable.number;
    this.drawingStart = undefined;
    this.draftRegion = undefined;
    this.teachingMessage = `Frame frozen. Draw a box around table ${this.teachingTable}.`;
  }

  finishTeaching(): void {
    this.isTeaching = false;
    this.teachingTable = undefined;
    this.drawingStart = undefined;
    this.draftRegion = undefined;
    this.teachingMessage = 'Table layout saved.';
    this.liveVideo?.nativeElement.play().catch(() => undefined);
  }

  startRegion(event: PointerEvent): void {
    const point = this.canvasPoint(event);
    if (!point || !this.teachingCanvas) return;
    this.teachingCanvas.nativeElement.setPointerCapture(event.pointerId);
    this.drawingStart = point;
    this.draftRegion = { x: point.x, y: point.y, width: 0, height: 0 };
  }

  drawRegion(event: PointerEvent): void {
    const point = this.canvasPoint(event);
    if (!point || !this.drawingStart) return;
    this.draftRegion = {
      x: this.drawingStart.x,
      y: this.drawingStart.y,
      width: point.x - this.drawingStart.x,
      height: point.y - this.drawingStart.y,
    };
    this.renderTeachingFrame();
  }

  finishRegion(event: PointerEvent): void {
    const point = this.canvasPoint(event);
    const selectedTable = this.tables.find((table) => table.number === this.teachingTable);
    if (!point || !this.drawingStart || !selectedTable || !this.teachingCanvas) return;

    const canvas = this.teachingCanvas.nativeElement;
    const x = Math.min(this.drawingStart.x, point.x);
    const y = Math.min(this.drawingStart.y, point.y);
    const width = Math.abs(point.x - this.drawingStart.x);
    const height = Math.abs(point.y - this.drawingStart.y);
    this.drawingStart = undefined;
    this.draftRegion = undefined;

    if (width < 8 || height < 8) {
      this.teachingMessage = 'Draw a larger box around the table.';
      this.renderTeachingFrame();
      return;
    }

    const frame = this.visibleVideoBounds(canvas);
    selectedTable.region = {
      x: (x - frame.left) / frame.width,
      y: (y - frame.top) / frame.height,
      width: width / frame.width,
      height: height / frame.height,
    };
    this.teachingMessage = `Table ${selectedTable.number} position saved.`;
    this.renderTeachingFrame();
    this.saveTableLayout();
  }

  private canvasPoint(event: PointerEvent): { x: number; y: number } | null {
    const canvas = this.teachingCanvas?.nativeElement;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const point = {
      x: Math.max(0, Math.min(canvas.width, (event.clientX - rect.left) * canvas.width / rect.width)),
      y: Math.max(0, Math.min(canvas.height, (event.clientY - rect.top) * canvas.height / rect.height)),
    };
    const frame = this.visibleVideoBounds(canvas);
    return point.x >= frame.left && point.x <= frame.left + frame.width && point.y >= frame.top && point.y <= frame.top + frame.height
      ? point
      : null;
  }

  private visibleVideoBounds(canvas: HTMLCanvasElement): { left: number; top: number; width: number; height: number } {
    const video = this.liveVideo?.nativeElement;
    const sourceWidth = video?.videoWidth || canvas.width;
    const sourceHeight = video?.videoHeight || canvas.height;
    const scale = Math.min(canvas.width / sourceWidth, canvas.height / sourceHeight);
    const width = sourceWidth * scale;
    const height = sourceHeight * scale;
    return {
      left: (canvas.width - width) / 2,
      top: (canvas.height - height) / 2,
      width,
      height,
    };
  }

  private renderTeachingFrame(): void {
    const canvas = this.teachingCanvas?.nativeElement;
    if (!canvas) return;

    const bounds = canvas.getBoundingClientRect();
    canvas.width = Math.max(1, Math.round(bounds.width));
    canvas.height = Math.max(1, Math.round(bounds.height));
    const context = canvas.getContext('2d');
    if (!context) return;
    const frame = this.visibleVideoBounds(canvas);

    for (const table of this.tables) {
      if (!table.region) continue;
      const isSelected = table.number === this.teachingTable;
      this.strokeRegion(context, {
        x: frame.left + table.region.x * frame.width,
        y: frame.top + table.region.y * frame.height,
        width: table.region.width * frame.width,
        height: table.region.height * frame.height,
      }, `Table ${table.number}`, isSelected ? '#ffb300' : '#1976d2');
    }
    if (this.draftRegion) {
      this.strokeRegion(context, this.draftRegion, `Table ${this.teachingTable}`, '#ffb300');
    }
  }

  private strokeRegion(context: CanvasRenderingContext2D, region: { x: number; y: number; width: number; height: number }, label: string, color: string): void {
    const x = region.width < 0 ? region.x + region.width : region.x;
    const y = region.height < 0 ? region.y + region.height : region.y;
    const width = Math.abs(region.width);
    const height = Math.abs(region.height);
    context.strokeStyle = color;
    context.lineWidth = 4;
    context.strokeRect(x, y, width, height);
    context.fillStyle = color;
    context.font = 'bold 20px sans-serif';
    context.fillText(label, x + 6, Math.max(22, y - 6));
  }

  private saveTableLayout(): void {
    this.http.put<TableLayout>('/api/video-monitor/table-layout', { tables: this.tables }).subscribe({
      error: () => this.teachingMessage = 'Could not save the table layout.',
    });
  }
}
