// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

import { Component, OnInit, OnDestroy, ViewChild, ElementRef, AfterViewChecked } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { MatCardModule } from '@angular/material/card';
import { MatInputModule } from '@angular/material/input';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatChipsModule } from '@angular/material/chips';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatDividerModule } from '@angular/material/divider';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { Subscription } from 'rxjs';
import { ChatService, ChatMessage, ChatStatus } from '../../services/chat.service';
import { VoiceService } from '../../services/voice.service';

@Component({
    selector: 'app-chat',
    imports: [
        CommonModule, FormsModule, MatCardModule, MatInputModule,
        MatButtonModule, MatIconModule, MatChipsModule, MatProgressBarModule,
        MatTooltipModule, MatDividerModule, MatFormFieldModule, MatSelectModule,
    ],
    template: `
    <div class="chat-container">
      <!-- Sidebar: Status & Tools -->
      <aside class="chat-sidebar">
        <div class="status-section">
          <h3><mat-icon>cloud</mat-icon> Connection Status</h3>
          <div class="status-item">
            <span class="status-dot" [class.connected]="status?.hermes?.reachable"></span>
            <span>Hermes Gateway</span>
          </div>
          <div class="status-item">
            <span class="status-dot" [class.connected]="status?.tableService?.connected"></span>
            <span>MQTT Broker</span>
          </div>
          <div class="status-item">
            <span class="status-dot" [class.connected]="voiceReachable"></span>
            <span>Voice Gateway</span>
          </div>
          <div class="status-detail" *ngIf="status?.hermes">
            <small>{{ status!.hermes!.url }}</small>
          </div>
        </div>

        <mat-divider></mat-divider>

        <div class="tools-section">
          <h3><mat-icon>build</mat-icon> Available Tools</h3>
          <div class="tool-chip" *ngFor="let tool of availableTools">
            <mat-icon class="tool-icon">{{ tool.icon }}</mat-icon>
            <span>{{ tool.name }}</span>
          </div>
        </div>

        <mat-divider></mat-divider>

        <div class="tables-section">
          <h3><mat-icon>table_restaurant</mat-icon> Table Status</h3>
          <div class="table-grid">
            <div *ngFor="let table of tableList" class="table-cell" [class]="'table-' + table.status" [matTooltip]="'Show snapshot of ' + table.id + ' (' + table.status + ')'" (click)="showSnapshot(table)">
              {{ table.number }}
            </div>
          </div>
          <div class="table-legend">
            <span><span class="legend-dot clean"></span>Clean</span>
            <span><span class="legend-dot occupied"></span>Occupied</span>
            <span><span class="legend-dot dirty"></span>Dirty</span>
          </div>
        </div>

        <button mat-stroked-button class="refresh-btn" (click)="refreshStatus()">
          <mat-icon>refresh</mat-icon> Refresh
        </button>
      </aside>

      <!-- Main Chat Area -->
      <main class="chat-main">
        <div class="chat-header">
          <h2><mat-icon>smart_toy</mat-icon> Agent Chat</h2>
          <span class="chat-subtitle">Powered by Hermes + MCP Tools</span>
          <span class="spacer"></span>
          <button mat-icon-button matTooltip="Clear conversation" (click)="clearChat()">
            <mat-icon>delete_sweep</mat-icon>
          </button>
        </div>

        <div class="messages-container" #messagesContainer>
          <div *ngIf="messages.length === 0" class="empty-state">
            <mat-icon class="empty-icon">forum</mat-icon>
            <h3>Start a conversation</h3>
            <p>Ask about table status, sales data, or give operational commands.</p>
            <div class="suggestions">
              <button mat-stroked-button *ngFor="let s of suggestions" (click)="sendSuggestion(s)">{{ s }}</button>
            </div>
          </div>

          <div *ngFor="let msg of messages" class="message" [class]="'message-' + msg.role">
            <div class="message-avatar">
              <mat-icon>{{ msg.role === 'user' ? 'person' : 'smart_toy' }}</mat-icon>
            </div>
            <div class="message-content">
              <div class="message-text" [innerHTML]="formatMessage(msg.content)"></div>
              <!-- Tool call indicators -->
              <div *ngIf="msg.toolCalls?.length" class="tool-calls">
                <div *ngFor="let tc of msg.toolCalls" class="tool-call-chip">
                  <mat-icon>build_circle</mat-icon>
                  <span class="tool-name">{{ tc.name }}</span>
                  <span class="tool-result" *ngIf="tc.result">✓</span>
                </div>
              </div>
              <!-- Throughput metrics -->
              <div *ngIf="msg.throughput && msg.role === 'assistant'" class="throughput-info">
                <span class="throughput-chip" matTooltip="Prefill (prompt processing) speed">
                  <mat-icon>login</mat-icon> {{ msg.throughput.prefillToksPerSec }} tok/s
                </span>
                <span class="throughput-chip" matTooltip="Decode (generation) speed">
                  <mat-icon>logout</mat-icon> {{ msg.throughput.decodeToksPerSec }} tok/s
                </span>
                <span class="throughput-chip ttft" *ngIf="msg.throughput.ttft" matTooltip="Time to first token">
                  TTFT {{ msg.throughput.ttft }}ms
                </span>
                <span class="throughput-chip" matTooltip="Input / Output tokens">
                  <mat-icon>token</mat-icon> {{ msg.throughput.promptTokens }} / {{ msg.throughput.completionTokens }}
                </span>
              </div>
              <!-- Streaming indicator -->
              <div *ngIf="msg.isStreaming" class="streaming-indicator">
                <span class="dot"></span><span class="dot"></span><span class="dot"></span>
              </div>
              <!-- Retry button for failed messages -->
              <div *ngIf="msg.failed" class="retry-row">
                <button mat-stroked-button class="retry-btn" (click)="retryMessage()">
                  <mat-icon>refresh</mat-icon> Retry
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- Input Area -->
        <div class="chat-input-area">
          <mat-progress-bar *ngIf="isLoading" mode="indeterminate" class="loading-bar"></mat-progress-bar>
          <div class="input-row">
            <mat-form-field appearance="outline" class="voice-lang-field" subscriptSizing="dynamic">
              <mat-label>Voice</mat-label>
              <mat-select [(ngModel)]="voiceSttLanguage" (ngModelChange)="onVoiceLanguageChange()">
                <mat-option value="auto">Auto</mat-option>
                <mat-option value="en">English</mat-option>
                <mat-option value="zh">中文</mat-option>
              </mat-select>
            </mat-form-field>
            <button mat-fab type="button"
              class="voice-button"
              [class.recording]="isRecording"
              [class.transcribing]="isTranscribing"
              [disabled]="isLoading || isTranscribing || !voiceSupported || voiceReachable === false"
              [matTooltip]="voiceTooltip"
              aria-label="Hold to talk"
              (pointerdown)="startRecording($event)"
              (pointerup)="stopRecording($event)"
              (pointercancel)="stopRecording($event)"
              (keydown.space)="startRecording($event)"
              (keyup.space)="stopRecording($event)">
              <mat-icon>{{ isTranscribing ? 'hourglass_top' : (isRecording ? 'stop' : 'mic') }}</mat-icon>
            </button>
            <input matInput
              [(ngModel)]="inputMessage"
              (keydown.enter)="sendMessage()"
              placeholder="Ask about tables, sales, or hold the microphone to talk..."
              [disabled]="isLoading || isTranscribing"
              class="chat-input" />
            <button mat-icon-button type="button"
              class="frame-button"
              matTooltip="Attach latest camera frame"
              [disabled]="isLoading || isTranscribing || isLoadingFrame"
              (click)="attachCurrentFrame()">
              <mat-icon>{{ isLoadingFrame ? 'hourglass_top' : 'photo_camera' }}</mat-icon>
            </button>
            <button mat-fab color="primary" (click)="sendMessage()" [disabled]="!inputMessage.trim() || isLoading">
              <mat-icon>send</mat-icon>
            </button>
          </div>
          <div class="frame-attachment" *ngIf="currentFrameUrl">
            <img [src]="currentFrameUrl" alt="Latest camera frame" />
            <span>Latest camera frame attached</span>
            <button mat-icon-button type="button" matTooltip="Remove attached frame" (click)="removeCurrentFrame()">
              <mat-icon>close</mat-icon>
            </button>
          </div>
          <div class="voice-feedback" *ngIf="isRecording || isTranscribing || voiceError" [class.error]="voiceError">
            <mat-icon>{{ voiceError ? 'error_outline' : (isRecording ? 'graphic_eq' : 'hearing') }}</mat-icon>
            <span>{{ voiceError || (isRecording ? 'Listening… release to send' : 'Transcribing speech…') }}</span>
          </div>
        </div>
      </main>
    </div>
  `,
    styles: [`
    :host { display: block; height: calc(100vh - 64px); }

    .chat-container {
      display: flex;
      height: 100%;
      background: var(--bg-primary, #fafafa);
    }

    /* Sidebar */
    .chat-sidebar {
      width: 280px;
      background: var(--bg-secondary, #fff);
      border-right: 1px solid var(--border-color, #e0e0e0);
      padding: 16px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }

    .chat-sidebar h3 {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 0.9em;
      margin: 8px 0 4px;
      color: var(--text-primary, #333);
    }

    .status-item {
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 4px 0;
      font-size: 0.85em;
      color: var(--text-primary, #333);
    }

    .status-dot {
      width: 8px; height: 8px;
      border-radius: 50%;
      background: #f44336;
    }
    .status-dot.connected { background: #4caf50; }

    .status-detail small {
      color: var(--text-secondary, #666);
      font-size: 0.75em;
    }

    .tool-chip {
      display: flex;
      align-items: center;
      gap: 6px;
      padding: 4px 8px;
      font-size: 0.8em;
      border-radius: 4px;
      background: rgba(0,0,0,0.04);
      margin: 2px 0;
      color: var(--text-primary, #333);
    }
    .tool-icon { font-size: 16px; width: 16px; height: 16px; color: var(--text-secondary, #666); }

    .table-grid {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 4px;
      margin: 8px 0;
    }
    .table-cell {
      width: 100%; aspect-ratio: 1;
      display: flex; align-items: center; justify-content: center;
      border: none;
      border-radius: 4px;
      font-size: 0.75em;
      font-weight: 600;
      color: #fff;
      cursor: pointer;
      transition: transform 0.15s ease, box-shadow 0.1s ease, filter 0.15s ease;
    }
    .table-cell:hover {
      transform: scale(1.08);
      box-shadow: 0 1px 4px rgba(0,0,0,0.3);
      filter: brightness(1.08);
    }
    .table-clean { background: #4caf50; }
    .table-occupied { background: #ff9800; }
    .table-dirty { background: #f44336; }

    .table-legend {
      display: flex; gap: 12px; font-size: 0.7em; color: var(--text-secondary, #666);
    }
    .table-legend span { display: flex; align-items: center; gap: 4px; }
    .legend-dot { width: 8px; height: 8px; border-radius: 50%; }
    .legend-dot.clean { background: #4caf50; }
    .legend-dot.occupied { background: #ff9800; }
    .legend-dot.dirty { background: #f44336; }

    .refresh-btn { margin-top: auto; }

    /* Main Chat */
    .chat-main {
      flex: 1;
      display: flex;
      flex-direction: column;
      min-width: 0;
    }

    .chat-header {
      display: flex;
      align-items: center;
      gap: 12px;
      padding: 12px 20px;
      background: var(--bg-secondary, #fff);
      border-bottom: 1px solid var(--border-color, #e0e0e0);
    }
    .chat-header h2 {
      display: flex; align-items: center; gap: 8px;
      margin: 0; font-size: 1.1em;
      color: var(--text-primary, #333);
    }
    .chat-subtitle { font-size: 0.8em; color: var(--text-secondary, #666); }
    .spacer { flex: 1; }

    .messages-container {
      flex: 1;
      overflow-y: auto;
      padding: 20px;
      display: flex;
      flex-direction: column;
      gap: 16px;
    }

    .empty-state {
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      height: 100%;
      text-align: center;
      color: var(--text-secondary, #666);
    }
    .empty-icon { font-size: 64px; width: 64px; height: 64px; opacity: 0.3; }
    .empty-state h3 { margin: 16px 0 8px; color: var(--text-primary, #333); }
    .suggestions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 16px; justify-content: center; }

    /* Messages */
    .message {
      display: flex;
      gap: 12px;
      max-width: 80%;
    }
    .message-user { align-self: flex-end; flex-direction: row-reverse; }
    .message-assistant { align-self: flex-start; }

    .message-avatar {
      width: 32px; height: 32px;
      border-radius: 50%;
      display: flex; align-items: center; justify-content: center;
      flex-shrink: 0;
    }
    .message-user .message-avatar { background: #1976d2; color: #fff; }
    .message-assistant .message-avatar { background: #7b1fa2; color: #fff; }
    .message-avatar mat-icon { font-size: 18px; width: 18px; height: 18px; }

    .message-content {
      background: var(--bg-secondary, #fff);
      border-radius: 12px;
      padding: 12px 16px;
      box-shadow: 0 1px 3px rgba(0,0,0,0.1);
      color: var(--text-primary, #333);
    }
    .message-user .message-content { background: #1976d2; color: #fff; }

    .message-text { white-space: pre-wrap; word-break: break-word; font-size: 0.9em; line-height: 1.5; }
    /* ::ng-deep is required because the image is injected via [innerHTML],
       so it does not carry the component's view-encapsulation attribute
       and a normally-scoped selector would never match it. */
    :host ::ng-deep .message-image {
      display: block;
      width: 100%;
      max-width: 480px;
      height: auto;
      border-radius: 8px;
      margin: 8px 0 4px;
      border: 1px solid rgba(0,0,0,0.15);
    }

    .tool-calls {
      display: flex; flex-wrap: wrap; gap: 4px; margin-top: 8px;
    }
    .tool-call-chip {
      display: flex; align-items: center; gap: 4px;
      padding: 2px 8px;
      background: rgba(123, 31, 162, 0.1);
      border-radius: 12px;
      font-size: 0.75em;
    }
    .tool-call-chip mat-icon { font-size: 14px; width: 14px; height: 14px; color: #7b1fa2; }
    .tool-name { font-weight: 500; }
    .tool-result { color: #4caf50; }

    .throughput-info {
      display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px;
      padding-top: 6px;
      border-top: 1px solid rgba(128,128,128,0.15);
    }
    .throughput-chip {
      display: flex; align-items: center; gap: 3px;
      font-size: 0.7em;
      color: var(--text-secondary, #666);
      background: rgba(128,128,128,0.08);
      padding: 2px 8px;
      border-radius: 10px;
    }
    .throughput-chip mat-icon {
      font-size: 12px; width: 12px; height: 12px;
      color: var(--text-secondary, #888);
    }
    .throughput-chip.ttft { font-style: italic; }

    .retry-row {
      margin-top: 8px;
    }
    .retry-btn {
      font-size: 0.8em;
      color: var(--accent, #1976d2);
      border-color: var(--accent, #1976d2);
    }
    .retry-btn mat-icon {
      font-size: 16px; width: 16px; height: 16px; margin-right: 4px;
    }

    .streaming-indicator {
      display: flex; gap: 4px; margin-top: 4px;
    }
    .streaming-indicator .dot {
      width: 6px; height: 6px; border-radius: 50%;
      background: #7b1fa2;
      animation: pulse 1.4s infinite;
    }
    .streaming-indicator .dot:nth-child(2) { animation-delay: 0.2s; }
    .streaming-indicator .dot:nth-child(3) { animation-delay: 0.4s; }
    @keyframes pulse { 0%, 80%, 100% { opacity: 0.3; } 40% { opacity: 1; } }

    /* Input */
    .chat-input-area {
      padding: 16px 20px;
      background: var(--bg-secondary, #fff);
      border-top: 1px solid var(--border-color, #e0e0e0);
    }
    .loading-bar { position: absolute; top: 0; left: 0; right: 0; }
    .input-row {
      display: flex; gap: 12px; align-items: center;
    }
    .frame-attachment {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-top: 8px;
      color: var(--text-secondary, #666);
      font-size: 0.85em;
    }
    .frame-attachment img {
      width: 72px;
      height: 42px;
      object-fit: cover;
      border-radius: 4px;
      border: 1px solid var(--border-color, #e0e0e0);
    }
    .frame-attachment button { margin-left: auto; }
    .voice-lang-field {
      width: 108px;
      flex: 0 0 auto;
      margin: 0;
      font-size: 0.85em;
    }
    .voice-lang-field ::ng-deep .mat-mdc-form-field-infix {
      min-height: 40px;
      padding-top: 8px;
      padding-bottom: 8px;
    }
    .chat-input {
      flex: 1;
      padding: 12px 16px;
      border: 1px solid var(--border-color, #e0e0e0);
      border-radius: 24px;
      font-size: 0.95em;
      outline: none;
      background: var(--bg-primary, #fafafa);
      color: var(--text-primary, #333);
    }
    .chat-input:focus { border-color: #1976d2; }

    .voice-button {
      flex: 0 0 auto;
      background: #455a64;
      color: #fff;
      touch-action: none;
      user-select: none;
    }
    .voice-button.recording {
      background: #d32f2f;
      animation: recording-pulse 1.2s ease-in-out infinite;
    }
    .voice-button.transcribing { background: #7b1fa2; }
    @keyframes recording-pulse {
      0%, 100% { box-shadow: 0 0 0 0 rgba(211, 47, 47, 0.45); }
      50% { box-shadow: 0 0 0 10px rgba(211, 47, 47, 0); }
    }
    .voice-feedback {
      display: flex;
      align-items: center;
      gap: 6px;
      min-height: 22px;
      margin: 6px 0 0 8px;
      color: var(--text-secondary, #666);
      font-size: 0.78em;
    }
    .voice-feedback mat-icon { width: 16px; height: 16px; font-size: 16px; }
    .voice-feedback.error { color: #d32f2f; }

    /* Dark mode fixes */
    :host-context(.dark-theme) .suggestions button {
      color: var(--text-primary, #e6e6e6);
      border-color: var(--border, #2a2a4a);
    }
    :host-context(.dark-theme) .refresh-btn {
      color: var(--text-primary, #e6e6e6);
      border-color: var(--border, #2a2a4a);
    }
    :host-context(.dark-theme) .chat-header button {
      color: var(--text-primary, #e6e6e6);
    }
    :host-context(.dark-theme) .input-row button {
      color: #fff;
    }
  `]
})
export class ChatComponent implements OnInit, OnDestroy, AfterViewChecked {
  @ViewChild('messagesContainer') messagesContainer!: ElementRef;

  messages: ChatMessage[] = [];
  inputMessage = '';
  isLoading = false;
  isRecording = false;
  isTranscribing = false;
  voiceSupported = false;
  voiceReachable: boolean | null = null;
  voiceError = '';
  voiceSttLanguage = 'auto';
  status: ChatStatus | null = null;
  tableList: { id: string; number: number; status: string }[] = [];

  private subscription?: Subscription;
  private mediaRecorder?: MediaRecorder;
  private voiceStream?: MediaStream;
  private audioChunks: Blob[] = [];
  private recordingRequested = false;
  private discardRecording = false;
  private statusInterval: any;
  private shouldScroll = false;
  private static readonly VOICE_STT_LANGUAGE_KEY = 'edgemart_voice_stt_language';

  availableTools = [
    { name: 'POS Sales & Products', icon: 'point_of_sale' },
    { name: 'Table Status (MQTT)', icon: 'table_restaurant' },
    { name: 'Customer Data', icon: 'people' },
    { name: 'Vision AI Events', icon: 'visibility' },
    { name: 'SQL Queries', icon: 'storage' },
  ];

  suggestions = [
    'Which tables need cleaning?',
    'Show me today\'s sales summary',
    'What are the busiest tables?',
    'List top-selling products',
  ];

  currentFrameUrl = '';
  isLoadingFrame = false;

  constructor(private chatService: ChatService, private voiceService: VoiceService) {}

  ngOnInit(): void {
    const micApisPresent = !!navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== 'undefined';
    this.voiceSupported = window.isSecureContext && micApisPresent;
    const savedVoiceLang = localStorage.getItem(ChatComponent.VOICE_STT_LANGUAGE_KEY);
    if (savedVoiceLang) this.voiceSttLanguage = savedVoiceLang;
    this.subscription = this.chatService.messages$.subscribe(msgs => {
      this.messages = msgs;
      this.shouldScroll = true;
    });
    this.refreshStatus();
    this.statusInterval = setInterval(() => this.refreshStatus(), 15000);
  }

  ngAfterViewChecked(): void {
    if (this.shouldScroll) {
      this.scrollToBottom();
      this.shouldScroll = false;
    }
  }

  ngOnDestroy(): void {
    this.subscription?.unsubscribe();
    clearInterval(this.statusInterval);
    this.recordingRequested = false;
    this.discardRecording = true;
    if (this.mediaRecorder && this.mediaRecorder.state !== 'inactive') {
      this.mediaRecorder.stop();
    }
    this.stopVoiceStream();
  }

  sendMessage(): void {
    const msg = this.inputMessage.trim();
    if (!msg || this.isLoading) return;

    const includeCurrentFrame = !!this.currentFrameUrl;
    this.inputMessage = '';
    this.currentFrameUrl = '';
    this.isLoading = true;

    this.chatService.sendMessage(msg, includeCurrentFrame).subscribe({
      next: () => {},
      error: () => { this.isLoading = false; },
      complete: () => { this.isLoading = false; },
    });
  }

  attachCurrentFrame(): void {
    if (this.isLoadingFrame || this.isLoading) return;
    this.isLoadingFrame = true;
    this.chatService.getCurrentFrame().subscribe({
      next: (frame) => {
        this.currentFrameUrl = frame.available && frame.url
          ? `${frame.url}?captured=${encodeURIComponent(frame.capturedAt || Date.now())}`
          : '';
        if (!this.currentFrameUrl) {
          this.voiceError = 'No recent camera frame is available. Open Video Monitor first.';
        }
        this.isLoadingFrame = false;
      },
      error: () => {
        this.voiceError = 'Could not get the latest camera frame.';
        this.isLoadingFrame = false;
      },
    });
  }

  removeCurrentFrame(): void {
    this.currentFrameUrl = '';
  }

  sendSuggestion(text: string): void {
    this.inputMessage = text;
    this.sendMessage();
  }

  showSnapshot(table: { number: number }): void {
    if (this.isLoading) return;
    const tableId = `table-${table.number}`;
    this.isLoading = true;
    this.chatService.prepareCurrentTableCrop(tableId).subscribe({
      next: (crop) => {
        this.chatService.addTableFramePreview(tableId, crop.cropUrl);
        this.chatService.analyzePreparedTableCrop(tableId).subscribe({
          next: (analysis) => {
            this.chatService.addTableFrameAnalysis(tableId, analysis.status, analysis.description);
            this.isLoading = false;
          },
          error: (error) => {
            const message = error?.error?.error || 'The displayed camera crop could not be analyzed.';
            this.chatService.addTableFrameAnalysis(tableId, 'unavailable', message);
            this.isLoading = false;
          },
        });
      },
      error: (error) => {
        const message = error?.error?.error || 'No recent camera frame is available.';
        this.chatService.addTableFrameAnalysis(tableId, 'unavailable', message);
        this.isLoading = false;
      },
    });
  }

  get voiceTooltip(): string {
    if (!window.isSecureContext) return 'Microphone access over HTTP requires localhost. Open this app on the demo host at http://localhost with the frontend port.';
    if (!this.voiceSupported) return 'Microphone is not available in this browser';
    if (this.voiceReachable === false) return 'Voice gateway is unavailable';
    if (this.isTranscribing) return 'Transcribing speech';
    return this.isRecording ? 'Release to transcribe and send' : 'Hold to talk';
  }

  async startRecording(event: Event): Promise<void> {
    event.preventDefault();
    if (this.recordingRequested || this.isRecording || this.isTranscribing || this.isLoading) return;

    this.voiceError = '';
    this.recordingRequested = true;
    this.discardRecording = false;
    if (event instanceof PointerEvent && event.currentTarget instanceof HTMLElement) {
      event.currentTarget.setPointerCapture(event.pointerId);
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!this.recordingRequested) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }

      this.voiceStream = stream;
      this.audioChunks = [];
      const mimeType = this.preferredAudioType();
      const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
      this.mediaRecorder = recorder;

      recorder.ondataavailable = dataEvent => {
        if (dataEvent.data.size > 0) this.audioChunks.push(dataEvent.data);
      };
      recorder.onerror = () => {
        this.voiceError = 'Microphone recording failed';
        this.isRecording = false;
        this.stopVoiceStream();
      };
      recorder.onstop = () => {
        this.isRecording = false;
        this.stopVoiceStream();
        if (this.discardRecording) return;
        const audio = new Blob(this.audioChunks, { type: recorder.mimeType || mimeType || 'application/octet-stream' });
        this.audioChunks = [];
        if (audio.size === 0) {
          this.voiceError = 'No audio was recorded';
          return;
        }
        this.transcribeAndSend(audio);
      };

      recorder.start(250);
      this.isRecording = true;
    } catch (err: any) {
      this.recordingRequested = false;
      this.isRecording = false;
      this.stopVoiceStream();
      this.voiceError = err?.name === 'NotAllowedError'
        ? 'Microphone permission was denied'
        : 'Unable to access the microphone';
    }
  }

  stopRecording(event?: Event): void {
    event?.preventDefault();
    this.recordingRequested = false;
    if (this.mediaRecorder && this.mediaRecorder.state === 'recording') {
      this.mediaRecorder.stop();
    }
  }

  clearChat(): void {
    this.chatService.clearConversation();
  }

  retryMessage(): void {
    if (this.isLoading) return;
    this.isLoading = true;
    const obs = this.chatService.retryLast();
    if (obs) {
      obs.subscribe({
        next: () => {},
        error: () => { this.isLoading = false; },
        complete: () => { this.isLoading = false; },
      });
    } else {
      this.isLoading = false;
    }
  }

  onVoiceLanguageChange(): void {
    localStorage.setItem(ChatComponent.VOICE_STT_LANGUAGE_KEY, this.voiceSttLanguage);
  }

  refreshStatus(): void {
    this.chatService.getStatus().subscribe({
      next: (status) => this.status = status,
      error: () => {},
    });
    this.voiceService.getStatus().subscribe({
      next: (voice) => this.voiceReachable = voice.reachable,
      error: () => this.voiceReachable = false,
    });
    this.chatService.getTableStatus().subscribe({
      next: (tables) => {
        this.tableList = Object.entries(tables).map(([id, data]: [string, any]) => ({
          id,
          number: parseInt(id.replace('table-', '')) || 0,
          status: data.status,
        })).sort((a, b) => a.number - b.number);
      },
      error: () => {},
    });
  }

  private transcribeAndSend(audio: Blob): void {
    this.isTranscribing = true;
    this.voiceService.transcribe(audio, this.voiceSttLanguage).subscribe({
      next: result => {
        this.isTranscribing = false;
        this.inputMessage = result.transcript.trim();
        if (this.inputMessage) this.sendMessage();
      },
      error: err => {
        this.isTranscribing = false;
        this.voiceError = err?.error?.error || 'Voice transcription failed';
      },
    });
  }

  private preferredAudioType(): string | undefined {
    const types = ['audio/ogg;codecs=opus', 'audio/webm;codecs=opus', 'audio/webm'];
    return types.find(type => MediaRecorder.isTypeSupported(type));
  }

  private stopVoiceStream(): void {
    this.voiceStream?.getTracks().forEach(track => track.stop());
    this.voiceStream = undefined;
  }

  formatMessage(content: string): string {
    if (!content) return '';
    // Basic markdown-like formatting
    let html = content
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
    // Render markdown images ![alt](url). Only allow safe URLs (bundled
    // assets or http(s)) so injected content can't produce arbitrary tags.
    html = html.replace(
      /!\[([^\]]*)\]\((\/assets\/[^)\s]+|\/api\/video-monitor\/file\/[^)\s]+|https?:\/\/[^)\s]+)\)/g,
      (_m, alt, url) => `<img class="message-image" src="${url}" alt="${alt}" loading="lazy" />`
    );
    return html
      .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
      .replace(/`(.*?)`/g, '<code>$1</code>')
      .replace(/\n/g, '<br>');
  }

  private scrollToBottom(): void {
    try {
      const el = this.messagesContainer?.nativeElement;
      if (el) el.scrollTop = el.scrollHeight;
    } catch {}
  }
}
