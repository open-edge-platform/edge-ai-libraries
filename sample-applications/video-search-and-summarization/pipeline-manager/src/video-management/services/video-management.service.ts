// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  BadGatewayException,
  ConflictException,
  Injectable,
  Logger,
  NotFoundException,
  OnModuleInit,
} from '@nestjs/common';
import { EventEmitter2 } from '@nestjs/event-emitter';
import { isAxiosError } from 'axios';
import { lastValueFrom } from 'rxjs';
import { DataPrepShimService } from 'src/data-prep/services/data-prep-shim.service';
import { DatastoreService } from 'src/datastore/services/datastore.service';
import { SocketEvent, SocketVideosSyncPayload } from 'src/events/socket.events';
import { FeaturesService } from 'src/features/features.service';
import { State, StateActionStatus } from 'src/state-manager/models/state.model';
import { StateService } from 'src/state-manager/services/state.service';
import { Video } from 'src/video-upload/models/video.model';
import { VideoService } from 'src/video-upload/services/video.service';
import {
  VideoDeleteRO,
  VideoUpdateDTO,
  VideoUpdateRO,
} from '../models/video-management.model';

/**
 * Edits and deletes videos in the library. Lives outside VideoUploadModule
 * because it needs the summary states, and StateManagerModule already depends
 * on VideoUploadModule (through SearchModule).
 */
@Injectable()
export class VideoManagementService implements OnModuleInit {
  private readonly logger = new Logger(VideoManagementService.name);

  constructor(
    private $video: VideoService,
    private $state: StateService,
    private $dataprep: DataPrepShimService,
    private $datastore: DatastoreService,
    private $features: FeaturesService,
    private $emitter: EventEmitter2,
  ) {}

  onModuleInit(): void {
    // Adding a summarized video to search must never delete it, even when its
    // content is already indexed under another video.
    this.$video.setDuplicateCleanupGuard(
      (videoId) => this.summariesOf(videoId).length > 0,
    );
  }

  /** True while a summary pipeline is still working on the video. */
  static isSummaryActive(state: State): boolean {
    const { status, audio } = state;
    // A failed request runs nothing further, whatever its parts still say.
    if (status.chunking === StateActionStatus.ERROR) {
      return false;
    }
    const running = StateActionStatus.IN_PROGRESS;
    // After chunking completes, `summarizing` stays NA until the last chunk
    // caption is done, so queued or running captions must count as active.
    const captioning = Object.values(state.frameSummaries ?? {}).some(
      (frameSummary) =>
        frameSummary.status === running ||
        frameSummary.status === StateActionStatus.READY,
    );
    // A request waiting for an ingestion slot is active too.
    const queued = StateActionStatus.QUEUED;
    return (
      captioning ||
      status.chunking === queued ||
      status.chunking === running ||
      status.videoChunking === running ||
      status.summarizing === running ||
      status.summarizing === StateActionStatus.READY ||
      audio?.status === running ||
      audio?.transcriptSummaryStatus === running
    );
  }

  private summariesOf(videoId: string): State[] {
    return this.$state
      .fetchAll()
      .filter((state) => state.video?.videoId === videoId);
  }

  private activeSummaryIds(videoId: string): string[] {
    return this.summariesOf(videoId)
      .filter((state) => VideoManagementService.isSummaryActive(state))
      .map((state) => state.stateId);
  }

  private searchEnabled(): boolean {
    return this.$features.hasFeature('search');
  }

  private storageKey(video: Video): { bucket: string; objectName: string } {
    return {
      bucket: video.dataStore?.bucket ?? this.$datastore.bucket,
      objectName: video.dataStore?.objectName ?? video.videoId,
    };
  }

  private notifyClients(payload: SocketVideosSyncPayload): void {
    this.$emitter.emit(SocketEvent.VIDEOS_SYNC, payload);
  }

  /**
   * Delete a video, its stored file, its embeddings and its summaries.
   * Refused with 409 while a summary or search-embedding job is running.
   */
  async deleteVideo(videoId: string): Promise<VideoDeleteRO> {
    const video = await this.$video.getVideo(videoId);
    if (!video) {
      throw new NotFoundException('Video not found');
    }

    const activeSummaryIds = this.activeSummaryIds(videoId);
    if (activeSummaryIds.length > 0) {
      throw new ConflictException({
        statusCode: 409,
        error: 'Conflict',
        message:
          'A summary of this video is still running. Wait for it to finish, ' +
          'or delete the summary first.',
        activeSummaryIds,
      });
    }

    if (this.$video.isSearchEmbeddingInProgress(videoId)) {
      throw new ConflictException(
        'Search embeddings are being created for this video. ' +
          'Try again when they finish.',
      );
    }

    // The stored media goes first: if that fails nothing else is touched.
    await this.deleteStoredMedia(video);

    const summaryIds = this.summariesOf(videoId).map((state) => state.stateId);
    for (const stateId of summaryIds) {
      await this.$state.remove(stateId);
    }

    await this.$video.removeVideoRecord(videoId);
    this.notifyClients({ videoId, action: 'deleted' });

    return { videoId, deletedSummaryIds: summaryIds };
  }

  private async deleteStoredMedia(video: Video): Promise<void> {
    if (this.searchEnabled()) {
      const { bucket, objectName } = this.storageKey(video);
      try {
        // Data-prep removes the embeddings, the stored file and the
        // duplicate-content marker together.
        await lastValueFrom(this.$dataprep.deleteMedia(bucket, objectName));
        return;
      } catch (error) {
        if (!(isAxiosError(error) && error.response?.status === 404)) {
          throw error;
        }
        // Nothing stored under the ID in data-prep; still try the file below.
        this.logger.warn(
          `Data-prep has no media for video ${video.videoId}; deleting the file directly`,
        );
      }
    }

    if (!video.url) {
      return;
    }
    try {
      await this.$datastore.deleteObject(video.url);
    } catch (error) {
      if (DatastoreService.isNotFoundError(error)) {
        return;
      }
      this.logger.error(
        `Could not delete the file of video ${video.videoId}: ${String(error)}`,
      );
      throw new BadGatewayException(
        'Could not delete the video file from object storage',
      );
    }
  }

  /**
   * Rename a video and/or replace its tags. When search is enabled and the
   * tags change, the tags stored on the video's embeddings are rewritten
   * first, so tag filters in search stay correct.
   */
  async updateVideo(
    videoId: string,
    changes: VideoUpdateDTO,
  ): Promise<VideoUpdateRO> {
    const video = await this.$video.getVideo(videoId);
    if (!video) {
      throw new NotFoundException('Video not found');
    }

    const patch: VideoUpdateDTO = {};
    if (changes.name !== undefined && changes.name !== video.name) {
      patch.name = changes.name;
    }
    if (
      changes.tags !== undefined &&
      !VideoManagementService.sameTags(video.tags ?? [], changes.tags)
    ) {
      patch.tags = changes.tags;
    }

    let updatedEmbeddings = 0;
    if (patch.tags && this.searchEnabled()) {
      updatedEmbeddings = await this.updateIndexedTags(video, patch.tags);
    }

    if (patch.name === undefined && patch.tags === undefined) {
      return { video, updatedEmbeddings };
    }

    const updated = await this.$video.updateVideoRecord(videoId, patch);
    if (!updated) {
      throw new NotFoundException('Video not found');
    }
    if (patch.name !== undefined) {
      await this.renameSummaryTitles(videoId, video.name, patch.name);
    }
    this.notifyClients({ videoId, action: 'updated' });

    return { video: updated, updatedEmbeddings };
  }

  /**
   * Summaries are titled after their video by default. Titles that still match
   * the old video name (with or without its extension) follow the rename;
   * custom titles are kept.
   */
  private async renameSummaryTitles(
    videoId: string,
    oldName: string,
    newName: string,
  ) {
    const stem = (name: string) => name.replace(/\.[^./\\]+$/, '');
    for (const state of this.summariesOf(videoId)) {
      let title = state.title;
      if (oldName && state.title === oldName && stem(oldName) !== oldName) {
        title = newName;
      } else if (stem(oldName) && state.title === stem(oldName)) {
        title = stem(newName);
      }
      if (title === state.title && state.video?.name === newName) {
        continue;
      }
      this.$state.update({
        ...state,
        title,
        video: { ...state.video, name: newName },
      });
      await this.$state.saveToDB(state.stateId);
    }
  }

  private async updateIndexedTags(video: Video, tags: string[]) {
    // Embeddings created while the tags change would keep the old tags.
    if (
      this.$video.isSearchEmbeddingInProgress(video.videoId) ||
      this.activeSummaryIds(video.videoId).length > 0
    ) {
      throw new ConflictException(
        'This video is being processed. Edit its tags when processing finishes.',
      );
    }

    const { bucket, objectName } = this.storageKey(video);
    try {
      const response = await lastValueFrom(
        this.$dataprep.updateMediaTags(bucket, objectName, tags),
      );
      return response.data?.updated_embeddings ?? 0;
    } catch (error) {
      // 404: the video has no embeddings, so there is nothing to rewrite.
      if (isAxiosError(error) && error.response?.status === 404) {
        return 0;
      }
      throw error;
    }
  }

  private static sameTags(current: string[], next: string[]): boolean {
    const a = new Set(current);
    const b = new Set(next);
    // A stored list with repeats is never "the same", so saving rewrites it once.
    return (
      a.size === current.length &&
      a.size === b.size &&
      [...a].every((tag) => b.has(tag))
    );
  }
}
