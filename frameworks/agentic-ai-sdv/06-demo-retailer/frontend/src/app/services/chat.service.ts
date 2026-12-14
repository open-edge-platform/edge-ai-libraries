// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, Subject, BehaviorSubject } from 'rxjs';
import { ExperienceService } from './experience.service';

export interface ChatMessage {
  role: 'user' | 'assistant' | 'system';
  content: string;
  timestamp: Date;
  toolCalls?: ToolCallInfo[];
  isStreaming?: boolean;
  throughput?: ThroughputInfo;
  failed?: boolean;
}

export interface ThroughputInfo {
  prefillToksPerSec: number;
  decodeToksPerSec: number;
  promptTokens?: number;
  completionTokens?: number;
  ttft?: number; // time to first token (ms)
}

export interface ToolCallInfo {
  name: string;
  arguments?: any;
  result?: string;
}

export interface ChatStatus {
  hermes: { url: string; reachable: boolean };
  tableService: { connected: boolean; brokerUrl: string; tableCount: number; subscribedTopics: string[] };
}

@Injectable({ providedIn: 'root' })
export class ChatService {
  private conversationId: string | null = null;
  private messagesSubject = new BehaviorSubject<ChatMessage[]>([]);
  messages$ = this.messagesSubject.asObservable();

  private streamingSubject = new Subject<string>();
  streaming$ = this.streamingSubject.asObservable();

  constructor(private http: HttpClient, private experienceService: ExperienceService) {}

  getMessages(): ChatMessage[] {
    return this.messagesSubject.value;
  }

  getStatus(): Observable<ChatStatus> {
    return this.http.get<ChatStatus>('/api/chat/status');
  }

  /**
   * Send a message and receive a streamed response via SSE.
   * Returns an observable that emits partial content as it arrives.
   */
  sendMessage(content: string, includeCurrentFrame = false): Observable<{ type: string; content: string; toolCalls?: ToolCallInfo[] }> {
    const messages = this.messagesSubject.value;

    // Add user message
    const userContent = includeCurrentFrame
      ? `![Latest camera frame](/api/video-monitor/file/current-frame.png?captured=${Date.now()})\n\n${content}`
      : content;
    const userMsg: ChatMessage = { role: 'user', content: userContent, timestamp: new Date() };
    this.messagesSubject.next([...messages, userMsg]);

    // Add placeholder for assistant response
    const assistantMsg: ChatMessage = { role: 'assistant', content: '', timestamp: new Date(), isStreaming: true, toolCalls: [] };
    this.messagesSubject.next([...this.messagesSubject.value, assistantMsg]);

    return new Observable(subscriber => {
      const history = messages.map(m => ({ role: m.role, content: m.content }));
      const requestStart = performance.now();
      let firstTokenTime: number | null = null;
      let tokenCount = 0;
      let promptTokens: number | undefined;
      let completionTokens: number | undefined;

      fetch('/api/chat', {
        method: 'POST',
        // Sent explicitly: this is a raw fetch (for SSE), so experienceInterceptor
        // — which only sees HttpClient traffic — cannot tag it. Without the
        // header the agent falls back to grocery and answers the Café tab with
        // grocery data.
        headers: {
          'Content-Type': 'application/json',
          'X-Experience': this.experienceService.current,
        },
        body: JSON.stringify({
          message: content,
          includeCurrentFrame,
          conversationId: this.conversationId,
          context: { history },
        }),
      }).then(async response => {
        if (!response.ok) {
          const errText = await response.text();
          subscriber.error(new Error(`Chat API error: ${response.status} - ${errText}`));
          return;
        }

        const reader = response.body!.getReader();
        const decoder = new TextDecoder();
        let fullContent = '';
        let buffer = '';
        const toolCalls: ToolCallInfo[] = [];

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;

          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split('\n');
          // Keep the last element as it may be an incomplete line
          buffer = lines.pop() || '';

          for (const line of lines) {
            if (!line.startsWith('data: ')) continue;
            const data = line.slice(6).trim();
            if (data === '[DONE]') {
              // Calculate throughput
              const endTime = performance.now();
              const ttft = firstTokenTime ? firstTokenTime - requestStart : undefined;
              const decodeTime = firstTokenTime ? endTime - firstTokenTime : endTime - requestStart;
              const estimatedPromptTokens = promptTokens || Math.ceil(content.length / 4);
              const finalCompletionTokens = completionTokens || tokenCount;

              const throughput: ThroughputInfo = {
                prefillToksPerSec: ttft && ttft > 0 ? Math.round(estimatedPromptTokens / (ttft / 1000)) : 0,
                decodeToksPerSec: decodeTime > 0 ? Math.round(finalCompletionTokens / (decodeTime / 1000) * 10) / 10 : 0,
                promptTokens: estimatedPromptTokens,
                completionTokens: finalCompletionTokens,
                ttft: ttft ? Math.round(ttft) : undefined,
              };

              // Finalize the assistant message
              const msgs = this.messagesSubject.value;
              const lastIdx = msgs.length - 1;
              msgs[lastIdx] = { ...msgs[lastIdx], content: fullContent, isStreaming: false, toolCalls, throughput };
              this.messagesSubject.next([...msgs]);
              subscriber.complete();
              return;
            }

            try {
              const parsed = JSON.parse(data);
              if (parsed.type === 'content') {
                if (!firstTokenTime) firstTokenTime = performance.now();
                tokenCount++;
                fullContent += parsed.content;
                // Update streaming message
                const msgs = this.messagesSubject.value;
                const lastIdx = msgs.length - 1;
                msgs[lastIdx] = { ...msgs[lastIdx], content: fullContent };
                this.messagesSubject.next([...msgs]);
                subscriber.next({ type: 'content', content: parsed.content });
              } else if (parsed.type === 'tool_call') {
                const tc: ToolCallInfo = { name: parsed.content?.[0]?.function?.name || 'unknown', arguments: parsed.content?.[0]?.function?.arguments };
                toolCalls.push(tc);
                subscriber.next({ type: 'tool_call', content: tc.name, toolCalls: [tc] });
              } else if (parsed.type === 'tool_result') {
                const existing = toolCalls.find(t => t.name === parsed.tool);
                if (existing) existing.result = parsed.result;
                subscriber.next({ type: 'tool_result', content: parsed.result });
              } else if (parsed.type === 'usage') {
                promptTokens = parsed.prompt_tokens;
                completionTokens = parsed.completion_tokens;
              } else if (parsed.type === 'error') {
                fullContent += `\n⚠️ ${parsed.content}`;
                const msgs = this.messagesSubject.value;
                const lastIdx = msgs.length - 1;
                msgs[lastIdx] = { ...msgs[lastIdx], content: fullContent, isStreaming: false };
                this.messagesSubject.next([...msgs]);
                subscriber.next({ type: 'error', content: parsed.content });
              }
            } catch {
              // Skip malformed lines
            }
          }
        }

        // Process any remaining buffered data
        if (buffer.trim().startsWith('data: ')) {
          const data = buffer.trim().slice(6).trim();
          if (data && data !== '[DONE]') {
            try {
              const parsed = JSON.parse(data);
              if (parsed.type === 'content') {
                fullContent += parsed.content;
              }
            } catch { /* ignore */ }
          }
        }

        // If stream ended without [DONE]
        const msgs = this.messagesSubject.value;
        const lastIdx = msgs.length - 1;
        msgs[lastIdx] = { ...msgs[lastIdx], content: fullContent, isStreaming: false, toolCalls };
        this.messagesSubject.next([...msgs]);
        subscriber.complete();
      }).catch(err => {
        // Update message with error and mark as failed
        const msgs = this.messagesSubject.value;
        const lastIdx = msgs.length - 1;
        msgs[lastIdx] = { ...msgs[lastIdx], content: `⚠️ Connection error: ${err.message}`, isStreaming: false, failed: true };
        this.messagesSubject.next([...msgs]);
        subscriber.error(err);
      });
    });
  }

  retryLast(): Observable<{ type: string; content: string; toolCalls?: ToolCallInfo[] }> | null {
    const msgs = this.messagesSubject.value;
    if (msgs.length < 2) return null;

    const lastMsg = msgs[msgs.length - 1];
    if (!lastMsg.failed) return null;

    // Find the last user message
    let userMsg = '';
    for (let i = msgs.length - 2; i >= 0; i--) {
      if (msgs[i].role === 'user') {
        userMsg = msgs[i].content;
        break;
      }
    }
    if (!userMsg) return null;

    // Remove the failed assistant message
    const trimmed = msgs.slice(0, -1);
    this.messagesSubject.next(trimmed);

    // Resend
    return this.sendMessage(userMsg);
  }

  clearConversation(): void {
    this.conversationId = null;
    this.messagesSubject.next([]);
  }

  getTableStatus(): Observable<any> {
    return this.http.get('/api/chat/tables');
  }

  getCurrentFrame(): Observable<{ available: boolean; capturedAt?: string; url?: string }> {
    return this.http.get<{ available: boolean; capturedAt?: string; url?: string }>(
      '/api/video-monitor/current-frame/status'
    );
  }

  prepareCurrentTableCrop(tableId: string): Observable<{ tableId: string; cropUrl: string }> {
    return this.http.get<{ tableId: string; cropUrl: string }>(
      `/api/chat/tables/${tableId}/current-frame/crop`
    );
  }

  analyzePreparedTableCrop(tableId: string): Observable<{ tableId: string; status: string; description: string }> {
    return this.http.post<{ tableId: string; status: string; description: string }>(
      `/api/chat/tables/${tableId}/current-frame/analyze`,
      {}
    );
  }

  addTableFramePreview(tableId: string, cropUrl: string): void {
    const messages = this.messagesSubject.value;
    this.messagesSubject.next([
      ...messages,
      { role: 'user', content: `Analyze the current camera frame for ${tableId}.`, timestamp: new Date() },
      { role: 'assistant', content: `Captured crop for Table ${tableId.replace('table-', '')}:\n\n![Current Table ${tableId.replace('table-', '')}](${cropUrl})`, timestamp: new Date() },
    ]);
  }

  addTableFrameAnalysis(tableId: string, status: string, description: string): void {
    this.messagesSubject.next([
      ...this.messagesSubject.value,
      { role: 'assistant', content: `Table ${tableId.replace('table-', '')}: ${status} - ${description}`, timestamp: new Date() },
    ]);
  }

  getDirtyTables(): Observable<any> {
    return this.http.get('/api/chat/tables/dirty');
  }
}
