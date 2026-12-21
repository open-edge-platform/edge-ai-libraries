// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

const MIN_SENTENCE_LENGTH = 16;
const SENTENCE_END = /[.!?;:](?=\s)|\n/g;

/** Remove Markdown syntax that text-to-speech models would read aloud. */
export function speakableText(text: string): string {
  return text
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[*_`#>|~]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * Split complete sentences off the start of streamed text.
 *
 * Returns the sentences and the number of characters consumed; the rest
 * waits for more tokens unless `final` is set.
 */
export function takeSentences(
  text: string,
  final: boolean,
): { sentences: string[]; consumed: number } {
  const sentences: string[] = [];
  let start = 0;
  for (const match of text.matchAll(SENTENCE_END)) {
    const end = match.index + match[0].length;
    const sentence = speakableText(text.slice(start, end));
    // Short fragments such as "Dr." or list numbers join the next sentence.
    if (sentence.length < MIN_SENTENCE_LENGTH) continue;
    sentences.push(sentence);
    start = end;
  }
  if (final) {
    const rest = speakableText(text.slice(start));
    if (rest) sentences.push(rest);
    start = text.length;
  }
  return { sentences, consumed: start };
}

/**
 * Synthesizes sentences one after another and plays them in order, so that
 * the next sentence is synthesized while the previous one is playing.
 */
export class SpeechQueue {
  private readonly abort = new AbortController();
  private synthesis: Promise<unknown> = Promise.resolve();
  private playback: Promise<void> = Promise.resolve();
  private audio: HTMLAudioElement | null = null;
  private started = false;
  private readonly synthesize: (
    text: string,
    signal: AbortSignal,
  ) => Promise<Blob>;
  private readonly onFirstAudio: () => void;
  private readonly onError: (message: string) => void;

  constructor(
    synthesize: (text: string, signal: AbortSignal) => Promise<Blob>,
    onFirstAudio: () => void,
    onError: (message: string) => void,
  ) {
    this.synthesize = synthesize;
    this.onFirstAudio = onFirstAudio;
    this.onError = onError;
  }

  enqueue(text: string) {
    const signal = this.abort.signal;
    const clip = this.synthesis.then(() => this.synthesize(text, signal));
    this.synthesis = clip.catch(() => undefined);
    this.playback = this.playback
      .then(async () => {
        const blob = await clip;
        if (!signal.aborted) await this.play(blob);
      })
      .catch((failure: unknown) => {
        if (signal.aborted) return;
        this.stop();
        this.onError(
          failure instanceof Error
            ? failure.message
            : "Speech playback failed.",
        );
      });
  }

  /** Resolves when everything enqueued so far has been played. */
  finished(): Promise<void> {
    return this.playback;
  }

  stop() {
    this.abort.abort();
    this.audio?.pause();
    this.audio = null;
  }

  private async play(blob: Blob) {
    const url = URL.createObjectURL(blob);
    const signal = this.abort.signal;
    try {
      const audio = new Audio(url);
      this.audio = audio;
      await new Promise<void>((resolve, reject) => {
        const done = () => resolve();
        audio.addEventListener("ended", done, { once: true });
        audio.addEventListener("error", () =>
          reject(new Error("The browser cannot play the synthesized speech.")),
        );
        signal.addEventListener("abort", done, { once: true });
        audio
          .play()
          .then(() => {
            if (!this.started) {
              this.started = true;
              this.onFirstAudio();
            }
          })
          .catch(reject);
      });
    } finally {
      URL.revokeObjectURL(url);
    }
  }
}
