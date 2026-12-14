// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

import { Injectable } from '@angular/core';
import { HttpClient, HttpHeaders } from '@angular/common/http';
import { Observable } from 'rxjs';

export interface VoiceStatus {
  reachable: boolean;
  url?: string;
}

export interface VoiceTranscription {
  transcript: string;
  language?: string;
  recordingId?: string;
}

@Injectable({ providedIn: 'root' })
export class VoiceService {
  constructor(private http: HttpClient) {}

  getStatus(): Observable<VoiceStatus> {
    return this.http.get<VoiceStatus>('/api/voice/status');
  }

  transcribe(audio: Blob, language: string = 'auto'): Observable<VoiceTranscription> {
    let headers = new HttpHeaders({
      'Content-Type': audio.type || 'application/octet-stream',
    });
    const hint = (language || 'auto').trim();
    if (hint && hint !== 'auto') {
      headers = headers.set('X-Voice-Language', hint);
    }
    return this.http.post<VoiceTranscription>('/api/voice/transcribe', audio, { headers });
  }
}
