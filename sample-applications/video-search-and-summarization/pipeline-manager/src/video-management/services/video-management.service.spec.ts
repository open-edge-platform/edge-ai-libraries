// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
// state.service imports uuid, whose ESM-only build Jest cannot load.
jest.mock('uuid', () => ({ v4: jest.fn() }));

import {
  BadGatewayException,
  ConflictException,
  NotFoundException,
} from '@nestjs/common';
import { EventEmitter2 } from '@nestjs/event-emitter';
import { Test, TestingModule } from '@nestjs/testing';
import { AxiosError, AxiosResponse } from 'axios';
import { of, throwError } from 'rxjs';
import { DataPrepShimService } from 'src/data-prep/services/data-prep-shim.service';
import { DatastoreService } from 'src/datastore/services/datastore.service';
import { SocketEvent } from 'src/events/socket.events';
import { FeaturesService } from 'src/features/features.service';
import { State, StateActionStatus } from 'src/state-manager/models/state.model';
import { StateService } from 'src/state-manager/services/state.service';
import { Video } from 'src/video-upload/models/video.model';
import { VideoService } from 'src/video-upload/services/video.service';
import { VideoManagementService } from './video-management.service';

const axiosError = (status: number) =>
  new AxiosError('failed', String(status), undefined, undefined, {
    status,
    data: {},
  } as AxiosResponse);

const makeState = (
  stateId: string,
  videoId: string,
  status: Partial<State['status']> = {},
): State =>
  ({
    stateId,
    video: { videoId },
    status: {
      dataStoreUpload: StateActionStatus.NA,
      summarizing: StateActionStatus.COMPLETE,
      chunking: StateActionStatus.COMPLETE,
      videoChunking: StateActionStatus.COMPLETE,
      ...status,
    },
  }) as unknown as State;

describe('VideoManagementService', () => {
  let service: VideoManagementService;
  let video: Video;
  let states: State[];
  let searchOn: boolean;

  const $video = {
    getVideo: jest.fn(),
    isSearchEmbeddingInProgress: jest.fn(),
    removeVideoRecord: jest.fn(),
    updateVideoRecord: jest.fn(),
  };
  const $state = {
    fetchAll: jest.fn(),
    remove: jest.fn(),
    update: jest.fn(),
    saveToDB: jest.fn(),
  };
  const $dataprep = { deleteMedia: jest.fn(), updateMediaTags: jest.fn() };
  const $datastore = { deleteObject: jest.fn(), bucket: 'default-bucket' };
  const $features = { hasFeature: jest.fn() };
  const $emitter = { emit: jest.fn() };

  beforeEach(async () => {
    jest.clearAllMocks();
    video = {
      videoId: 'v1',
      name: 'clip.mp4',
      url: 'v1/source.mp4',
      tags: ['a', 'b'],
      createdAt: '',
      updatedAt: '',
      searchEmbeddings: true,
      dataStore: { bucket: 'videos', objectName: 'v1', fileName: 'clip.mp4' },
    };
    states = [];
    searchOn = true;

    $video.getVideo.mockImplementation(async (id: string) =>
      id === video.videoId ? video : null,
    );
    $video.isSearchEmbeddingInProgress.mockReturnValue(false);
    $video.removeVideoRecord.mockResolvedValue(true);
    $video.updateVideoRecord.mockImplementation(
      async (_id: string, patch: Partial<Video>) => ({ ...video, ...patch }),
    );
    $state.fetchAll.mockImplementation(() => states);
    $features.hasFeature.mockImplementation(() => searchOn);
    $dataprep.deleteMedia.mockReturnValue(of({ data: { status: 'success' } }));
    $dataprep.updateMediaTags.mockReturnValue(
      of({ data: { status: 'success', updated_embeddings: 7 } }),
    );

    const module: TestingModule = await Test.createTestingModule({
      providers: [
        VideoManagementService,
        { provide: VideoService, useValue: $video },
        { provide: StateService, useValue: $state },
        { provide: DataPrepShimService, useValue: $dataprep },
        { provide: DatastoreService, useValue: $datastore },
        { provide: FeaturesService, useValue: $features },
        { provide: EventEmitter2, useValue: $emitter },
      ],
    }).compile();

    service = module.get(VideoManagementService);
  });

  describe('duplicate cleanup guard', () => {
    it('protects only videos that have summaries', () => {
      const setGuard = jest.fn();
      (service as any).$video.setDuplicateCleanupGuard = setGuard;
      service.onModuleInit();
      const keep = setGuard.mock.calls[0][0] as (id: string) => boolean;

      expect(keep('v1')).toBe(false);
      states = [
        { stateId: 's1', video: { videoId: 'v1' } } as unknown as State,
      ];
      expect(keep('v1')).toBe(true);
      expect(keep('other')).toBe(false);
    });
  });

  describe('deleteVideo', () => {
    it('returns 404 for an unknown video', async () => {
      await expect(service.deleteVideo('missing')).rejects.toBeInstanceOf(
        NotFoundException,
      );
    });

    it.each([
      ['chunking', { chunking: StateActionStatus.IN_PROGRESS }],
      ['queued summary', { summarizing: StateActionStatus.READY }],
      ['summarizing', { summarizing: StateActionStatus.IN_PROGRESS }],
    ])('refuses while a summary is running (%s)', async (_label, status) => {
      states = [makeState('s1', 'v1', status), makeState('s2', 'v1')];

      const error = await service.deleteVideo('v1').catch((e) => e);

      expect(error).toBeInstanceOf(ConflictException);
      expect((error as ConflictException).getResponse()).toMatchObject({
        activeSummaryIds: ['s1'],
      });
      expect($dataprep.deleteMedia).not.toHaveBeenCalled();
      expect($video.removeVideoRecord).not.toHaveBeenCalled();
    });

    it('refuses while chunk captions are still pending after chunking', async () => {
      const captioning = {
        ...makeState('s1', 'v1', { summarizing: StateActionStatus.NA }),
        frameSummaries: {
          '1#2': { status: StateActionStatus.COMPLETE },
          '3#4': { status: StateActionStatus.READY },
        },
      } as unknown as State;
      const captioned = {
        ...makeState('s2', 'v1'),
        frameSummaries: { '1#2': { status: StateActionStatus.COMPLETE } },
      } as unknown as State;
      states = [captioning, captioned];

      const error = await service.deleteVideo('v1').catch((e) => e);

      expect(error).toBeInstanceOf(ConflictException);
      expect((error as ConflictException).getResponse()).toMatchObject({
        activeSummaryIds: ['s1'],
      });
    });

    it('does not count a failed summary with stale running parts as active', async () => {
      const failed = {
        ...makeState('s1', 'v1', {
          chunking: StateActionStatus.ERROR,
          summarizing: StateActionStatus.ERROR,
        }),
        frameSummaries: { '1#2': { status: StateActionStatus.IN_PROGRESS } },
        audio: { transcriptSummaryStatus: StateActionStatus.IN_PROGRESS },
      } as unknown as State;
      states = [failed];

      await expect(service.deleteVideo('v1')).resolves.toMatchObject({
        deletedSummaryIds: ['s1'],
      });
    });

    it('refuses while search embeddings are being created', async () => {
      $video.isSearchEmbeddingInProgress.mockReturnValue(true);

      await expect(service.deleteVideo('v1')).rejects.toBeInstanceOf(
        ConflictException,
      );
      expect($dataprep.deleteMedia).not.toHaveBeenCalled();
    });

    it('deletes through data-prep, cascades summaries and notifies clients', async () => {
      states = [makeState('s1', 'v1'), makeState('other', 'v2')];

      await expect(service.deleteVideo('v1')).resolves.toEqual({
        videoId: 'v1',
        deletedSummaryIds: ['s1'],
      });

      expect($dataprep.deleteMedia).toHaveBeenCalledWith('videos', 'v1');
      expect($datastore.deleteObject).not.toHaveBeenCalled();
      expect($state.remove).toHaveBeenCalledTimes(1);
      expect($state.remove).toHaveBeenCalledWith('s1');
      expect($video.removeVideoRecord).toHaveBeenCalledWith('v1');
      expect($emitter.emit).toHaveBeenCalledWith(SocketEvent.VIDEOS_SYNC, {
        videoId: 'v1',
        action: 'deleted',
      });
    });

    it('falls back to the object store when data-prep has nothing stored', async () => {
      $dataprep.deleteMedia.mockReturnValue(throwError(() => axiosError(404)));

      await service.deleteVideo('v1');

      expect($datastore.deleteObject).toHaveBeenCalledWith('v1/source.mp4');
      expect($video.removeVideoRecord).toHaveBeenCalledWith('v1');
    });

    it('stops before touching summaries or the record when data-prep fails', async () => {
      states = [makeState('s1', 'v1')];
      $dataprep.deleteMedia.mockReturnValue(throwError(() => axiosError(500)));

      await expect(service.deleteVideo('v1')).rejects.toBeInstanceOf(
        AxiosError,
      );
      expect($state.remove).not.toHaveBeenCalled();
      expect($video.removeVideoRecord).not.toHaveBeenCalled();
    });

    it('deletes the stored file directly when search is off', async () => {
      searchOn = false;

      await service.deleteVideo('v1');

      expect($dataprep.deleteMedia).not.toHaveBeenCalled();
      expect($datastore.deleteObject).toHaveBeenCalledWith('v1/source.mp4');
    });

    it('maps an object-store failure to 502', async () => {
      searchOn = false;
      $datastore.deleteObject.mockRejectedValue(new Error('boom'));

      await expect(service.deleteVideo('v1')).rejects.toBeInstanceOf(
        BadGatewayException,
      );
      expect($video.removeVideoRecord).not.toHaveBeenCalled();
    });
  });

  describe('updateVideo', () => {
    it('returns 404 for an unknown video', async () => {
      await expect(
        service.updateVideo('missing', { name: 'x' }),
      ).rejects.toBeInstanceOf(NotFoundException);
    });

    it('renames summary titles that still follow the video name', async () => {
      states = [
        { ...makeState('s1', 'v1'), title: 'clip' },
        { ...makeState('s2', 'v1'), title: 'clip.mp4' },
        { ...makeState('s3', 'v1'), title: 'Kitchen review' },
      ];

      await service.updateVideo('v1', { name: 'lobby.mp4' });

      const updated = $state.update.mock.calls.map(([state]: [State]) => [
        state.stateId,
        state.title,
        state.video.name,
      ]);
      expect(updated).toEqual([
        ['s1', 'lobby', 'lobby.mp4'],
        ['s2', 'lobby.mp4', 'lobby.mp4'],
        ['s3', 'Kitchen review', 'lobby.mp4'],
      ]);
      expect($state.saveToDB).toHaveBeenCalledTimes(3);
    });

    it('keeps extension-less titles extension-less', async () => {
      video = { ...video, name: 'clip' };
      states = [{ ...makeState('s1', 'v1'), title: 'clip' }];

      await service.updateVideo('v1', { name: 'lobby.mp4' });

      expect($state.update.mock.calls[0][0].title).toBe('lobby');
    });

    it('leaves summaries alone when only the tags change', async () => {
      states = [{ ...makeState('s1', 'v1'), title: 'clip' }];
      searchOn = false;

      await service.updateVideo('v1', { tags: ['c'] });

      expect($state.update).not.toHaveBeenCalled();
    });

    it('renames without touching the search index', async () => {
      const result = await service.updateVideo('v1', { name: 'Renamed' });

      expect($dataprep.updateMediaTags).not.toHaveBeenCalled();
      expect($video.updateVideoRecord).toHaveBeenCalledWith('v1', {
        name: 'Renamed',
      });
      expect(result).toEqual({
        video: expect.objectContaining({ name: 'Renamed' }),
        updatedEmbeddings: 0,
      });
      expect($emitter.emit).toHaveBeenCalledWith(SocketEvent.VIDEOS_SYNC, {
        videoId: 'v1',
        action: 'updated',
      });
    });

    it('rewrites indexed tags before saving the new tags', async () => {
      const result = await service.updateVideo('v1', { tags: ['a', 'c'] });

      expect($dataprep.updateMediaTags).toHaveBeenCalledWith('videos', 'v1', [
        'a',
        'c',
      ]);
      expect($video.updateVideoRecord).toHaveBeenCalledWith('v1', {
        tags: ['a', 'c'],
      });
      expect(result.updatedEmbeddings).toBe(7);
    });

    it('saves tags when the video has no embeddings (data-prep 404)', async () => {
      $dataprep.updateMediaTags.mockReturnValue(
        throwError(() => axiosError(404)),
      );

      const result = await service.updateVideo('v1', { tags: ['c'] });

      expect($video.updateVideoRecord).toHaveBeenCalledWith('v1', {
        tags: ['c'],
      });
      expect(result.updatedEmbeddings).toBe(0);
    });

    it('keeps the old tags when the index update fails', async () => {
      $dataprep.updateMediaTags.mockReturnValue(
        throwError(() => axiosError(502)),
      );

      await expect(
        service.updateVideo('v1', { tags: ['c'] }),
      ).rejects.toBeInstanceOf(AxiosError);
      expect($video.updateVideoRecord).not.toHaveBeenCalled();
    });

    it('does not call data-prep when search is off', async () => {
      searchOn = false;

      await service.updateVideo('v1', { tags: ['c'] });

      expect($dataprep.updateMediaTags).not.toHaveBeenCalled();
      expect($video.updateVideoRecord).toHaveBeenCalledWith('v1', {
        tags: ['c'],
      });
    });

    it('is a no-op when nothing changes (same tags in another order)', async () => {
      const result = await service.updateVideo('v1', {
        name: 'clip.mp4',
        tags: ['b', 'a'],
      });

      expect(result).toEqual({ video, updatedEmbeddings: 0 });
      expect($dataprep.updateMediaTags).not.toHaveBeenCalled();
      expect($video.updateVideoRecord).not.toHaveBeenCalled();
      expect($emitter.emit).not.toHaveBeenCalled();
    });

    it('rewrites a stored tag list that repeats a tag', async () => {
      video = { ...video, tags: ['a', 'a'] };

      await service.updateVideo('v1', { tags: ['a'] });

      expect($video.updateVideoRecord).toHaveBeenCalledWith('v1', {
        tags: ['a'],
      });
    });

    it('refuses a tag change while the video is being processed', async () => {
      states = [
        makeState('s1', 'v1', { summarizing: StateActionStatus.IN_PROGRESS }),
      ];

      await expect(
        service.updateVideo('v1', { tags: ['c'] }),
      ).rejects.toBeInstanceOf(ConflictException);
      expect($video.updateVideoRecord).not.toHaveBeenCalled();
    });

    it('allows a rename while the video is being processed', async () => {
      states = [
        makeState('s1', 'v1', { summarizing: StateActionStatus.IN_PROGRESS }),
      ];

      await service.updateVideo('v1', { name: 'Renamed' });

      expect($video.updateVideoRecord).toHaveBeenCalled();
    });
  });
});
