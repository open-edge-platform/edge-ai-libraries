// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Injectable, Logger } from '@nestjs/common';
import { EventEmitter2, OnEvent } from '@nestjs/event-emitter';
import { StreamEvents } from 'src/events/Pipeline.events';
import { SocketEvent } from 'src/events/socket.events';
import { StreamShimService } from 'src/streams/services/stream-shim.service';
import { TagsDbService } from './tags-db.service';
import { VideoDbService } from './video-db.service';

@Injectable()
export class TagsService {
  /** Live-stream tags already in the table; skips the write on every poll. */
  private registeredStreamTags = new Set<string>();
  private registeringStreamTags = false;
  /** Serialises adds and prunes so a prune never drops a tag being added. */
  private queue: Promise<unknown> = Promise.resolve();

  constructor(
    private $tagDB: TagsDbService,
    private $emitter: EventEmitter2,
    private $videoDB: VideoDbService,
    private $streams: StreamShimService,
  ) {}

  private exclusive<T>(task: () => Promise<T>): Promise<T> {
    const run = this.queue.then(task, task);
    this.queue = run.catch(() => undefined);
    return run;
  }

  /** Tell connected UIs to reload `GET /tags`. */
  notifyChanged() {
    this.$emitter.emit(SocketEvent.TAGS_SYNC);
  }

  addTags(tags: string[]) {
    return this.exclusive(() => this.insertTags(tags));
  }

  private async insertTags(tags: string[]) {
    const uniqueTags = Array.from(new Set(tags));
    if (uniqueTags.length === 0) {
      return;
    }

    const existingTags = await this.$tagDB.readAll();
    const existingTagNames = new Set(existingTags.map((tag) => tag.tag));

    const newTags = uniqueTags.filter((tag) => !existingTagNames.has(tag));
    if (newTags.length === 0) {
      return;
    }

    const created = await this.$tagDB.createMany(newTags);
    this.notifyChanged();
    return created;
  }

  /**
   * Live-stream tags are stored by dataprep, not here, so `GET /tags` would
   * miss them. The stream poller reports them on every tick; only unseen tags
   * hit the database, one write at a time (the table has no unique
   * constraint). A failed write is logged and retried on the next tick.
   */
  @OnEvent(StreamEvents.TAGS_SEEN)
  async onStreamTags(tags: string[]) {
    const unseen = tags
      .map((tag) => tag.trim())
      .filter((tag) => tag && !this.registeredStreamTags.has(tag));
    if (!unseen.length || this.registeringStreamTags) {
      return;
    }
    this.registeringStreamTags = true;
    try {
      await this.addTags(unseen);
      unseen.forEach((tag) => this.registeredStreamTags.add(tag));
    } catch (error) {
      Logger.warn(
        `Could not register live stream tags: ${
          error instanceof Error ? error.message : String(error)
        }`,
        TagsService.name,
      );
    } finally {
      this.registeringStreamTags = false;
    }
  }

  /**
   * Remove `candidates` from the tag list when no video and no live stream
   * uses them any more. Call with the tags a video or stream just lost.
   * Fails safe: if the live-stream list cannot be read, nothing is removed.
   * Never throws; returns the tags that were removed.
   */
  pruneUnused(candidates: string[]): Promise<string[]> {
    const unique = Array.from(
      new Set(candidates.map((tag) => tag?.trim()).filter(Boolean)),
    );
    if (!unique.length) {
      return Promise.resolve([]);
    }
    return this.exclusive(async () => {
      try {
        const inUse = await this.tagsInUse();
        const unused = unique.filter((tag) => !inUse.has(tag));
        if (!unused.length) {
          return [];
        }
        const removed = await this.$tagDB.removeByNames(unused);
        unused.forEach((tag) => this.registeredStreamTags.delete(tag));
        if (removed > 0) {
          Logger.log(`Removed unused tags: ${unused.join(', ')}`, TagsService.name);
          this.notifyChanged();
        }
        return unused;
      } catch (error) {
        Logger.warn(
          `Skipped removing unused tags: ${
            error instanceof Error ? error.message : String(error)
          }`,
          TagsService.name,
        );
        return [];
      }
    });
  }

  /** Tags on any video or live stream. Throws if streams cannot be listed. */
  private async tagsInUse(): Promise<Set<string>> {
    const inUse = new Set<string>();
    const videos = await this.$videoDB.readAll();
    videos.forEach((video) => (video.tags ?? []).forEach((tag) => inUse.add(tag)));
    if (this.$streams.isConfigured) {
      const { streams } = await this.$streams.list();
      (streams ?? []).forEach((stream) =>
        (stream?.tags ?? []).forEach((tag) => inUse.add(tag)),
      );
    }
    return inUse;
  }

  /** Payload: tags a live stream lost through an edit or removal. */
  @OnEvent(StreamEvents.TAGS_RELEASED)
  async onStreamTagsReleased(tags: string[]) {
    await this.pruneUnused(tags ?? []);
  }
}
