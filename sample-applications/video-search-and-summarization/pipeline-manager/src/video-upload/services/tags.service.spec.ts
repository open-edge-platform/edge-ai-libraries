// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Test, TestingModule } from '@nestjs/testing';
import { TagsService } from './tags.service';
import { TagsDbService } from './tags-db.service';
import { EventEmitter2 } from '@nestjs/event-emitter';
import { SocketEvent } from 'src/events/socket.events';
import { StreamShimService } from 'src/streams/services/stream-shim.service';
import { VideoDbService } from './video-db.service';

describe('TagsService', () => {
  let service: TagsService;
  let tagsDbService: jest.Mocked<TagsDbService>;
  let emit: jest.Mock;
  let videoDb: { readAll: jest.Mock };
  let streams: { isConfigured: boolean; list: jest.Mock };

  const mockExistingTags = [
    { dbId: 1, tag: 'existing-tag-1', createdAt: '2023-01-01', updatedAt: '2023-01-01' },
    { dbId: 2, tag: 'existing-tag-2', createdAt: '2023-01-01', updatedAt: '2023-01-01' }
  ];

  beforeEach(async () => {
    const tagsDbServiceMock = {
      create: jest.fn(),
      createMany: jest.fn(),
      readAll: jest.fn(),
      read: jest.fn(),
      remove: jest.fn(),
      removeByNames: jest.fn().mockResolvedValue(1),
    };
    videoDb = { readAll: jest.fn().mockResolvedValue([]) };
    streams = {
      isConfigured: true,
      list: jest.fn().mockResolvedValue({ count: 0, streams: [] }),
    };

    const module: TestingModule = await Test.createTestingModule({
      providers: [
        TagsService,
        { provide: TagsDbService, useValue: tagsDbServiceMock },
        { provide: EventEmitter2, useValue: { emit: (emit = jest.fn()) } },
        { provide: VideoDbService, useValue: videoDb },
        { provide: StreamShimService, useValue: streams },
      ],
    }).compile();

    service = module.get<TagsService>(TagsService);
    tagsDbService = module.get(TagsDbService) as jest.Mocked<TagsDbService>;
  });

  it('should be defined', () => {
    expect(service).toBeDefined();
  });

  describe('addTags', () => {
    it('should add new tags that do not exist in database', async () => {
      const newTags = ['new-tag-1', 'new-tag-2'];
      const createdTags = [
        { dbId: 3, tag: 'new-tag-1', createdAt: '2023-01-02', updatedAt: '2023-01-02' },
        { dbId: 4, tag: 'new-tag-2', createdAt: '2023-01-02', updatedAt: '2023-01-02' }
      ];

      tagsDbService.readAll.mockResolvedValue(mockExistingTags);
      tagsDbService.createMany.mockResolvedValue(createdTags);

      const result = await service.addTags(newTags);

      expect(tagsDbService.readAll).toHaveBeenCalledTimes(1);
      expect(tagsDbService.createMany).toHaveBeenCalledWith(newTags);
      expect(result).toEqual(createdTags);
      expect(emit).toHaveBeenCalledWith(SocketEvent.TAGS_SYNC);
    });

    it('should filter out existing tags and only add new ones', async () => {
      const tagsToAdd = ['existing-tag-1', 'new-tag-1', 'existing-tag-2', 'new-tag-2'];
      const expectedNewTags = ['new-tag-1', 'new-tag-2'];
      const createdTags = [
        { dbId: 3, tag: 'new-tag-1', createdAt: '2023-01-02', updatedAt: '2023-01-02' },
        { dbId: 4, tag: 'new-tag-2', createdAt: '2023-01-02', updatedAt: '2023-01-02' }
      ];

      tagsDbService.readAll.mockResolvedValue(mockExistingTags);
      tagsDbService.createMany.mockResolvedValue(createdTags);

      const result = await service.addTags(tagsToAdd);

      expect(tagsDbService.readAll).toHaveBeenCalledTimes(1);
      expect(tagsDbService.createMany).toHaveBeenCalledWith(expectedNewTags);
      expect(result).toEqual(createdTags);
    });

    it('should remove duplicate tags from input before processing', async () => {
      const duplicateTags = ['new-tag-1', 'new-tag-2', 'new-tag-1', 'new-tag-2'];
      const expectedUniqueTags = ['new-tag-1', 'new-tag-2'];
      const createdTags = [
        { dbId: 3, tag: 'new-tag-1', createdAt: '2023-01-02', updatedAt: '2023-01-02' },
        { dbId: 4, tag: 'new-tag-2', createdAt: '2023-01-02', updatedAt: '2023-01-02' }
      ];

      tagsDbService.readAll.mockResolvedValue([]);
      tagsDbService.createMany.mockResolvedValue(createdTags);

      const result = await service.addTags(duplicateTags);

      expect(tagsDbService.readAll).toHaveBeenCalledTimes(1);
      expect(tagsDbService.createMany).toHaveBeenCalledWith(expectedUniqueTags);
      expect(result).toEqual(createdTags);
    });

    it('should return early when input tags array is empty', async () => {
      const result = await service.addTags([]);

      expect(tagsDbService.readAll).not.toHaveBeenCalled();
      expect(tagsDbService.createMany).not.toHaveBeenCalled();
      expect(result).toBeUndefined();
    });

    it('should return early when all tags already exist', async () => {
      const existingTagNames = ['existing-tag-1', 'existing-tag-2'];

      tagsDbService.readAll.mockResolvedValue(mockExistingTags);

      const result = await service.addTags(existingTagNames);

      expect(tagsDbService.readAll).toHaveBeenCalledTimes(1);
      expect(tagsDbService.createMany).not.toHaveBeenCalled();
      expect(result).toBeUndefined();
      expect(emit).not.toHaveBeenCalled();
    });

    it('should handle empty existing tags in database', async () => {
      const newTags = ['tag-1', 'tag-2'];
      const createdTags = [
        { dbId: 1, tag: 'tag-1', createdAt: '2023-01-02', updatedAt: '2023-01-02' },
        { dbId: 2, tag: 'tag-2', createdAt: '2023-01-02', updatedAt: '2023-01-02' }
      ];

      tagsDbService.readAll.mockResolvedValue([]);
      tagsDbService.createMany.mockResolvedValue(createdTags);

      const result = await service.addTags(newTags);

      expect(tagsDbService.readAll).toHaveBeenCalledTimes(1);
      expect(tagsDbService.createMany).toHaveBeenCalledWith(newTags);
      expect(result).toEqual(createdTags);
    });

    it('should handle database errors gracefully', async () => {
      const newTags = ['new-tag-1'];
      const dbError = new Error('Database connection failed');

      tagsDbService.readAll.mockRejectedValue(dbError);

      await expect(service.addTags(newTags)).rejects.toThrow(dbError);
      expect(tagsDbService.readAll).toHaveBeenCalledTimes(1);
      expect(tagsDbService.createMany).not.toHaveBeenCalled();
    });

    it('should handle createMany errors gracefully', async () => {
      const newTags = ['new-tag-1'];
      const createError = new Error('Failed to create tags');

      tagsDbService.readAll.mockResolvedValue([]);
      tagsDbService.createMany.mockRejectedValue(createError);

      await expect(service.addTags(newTags)).rejects.toThrow(createError);
      expect(tagsDbService.readAll).toHaveBeenCalledTimes(1);
      expect(tagsDbService.createMany).toHaveBeenCalledWith(newTags);
    });
  });
  describe('onStreamTags', () => {
    it('registers unseen live stream tags, trimmed', async () => {
      tagsDbService.readAll.mockResolvedValue(mockExistingTags);
      tagsDbService.createMany.mockResolvedValue([]);

      await service.onStreamTags([' cam-lobby ', 'existing-tag-1', '']);

      expect(tagsDbService.createMany).toHaveBeenCalledWith(['cam-lobby']);
    });

    it('skips the database once the tags are registered', async () => {
      tagsDbService.readAll.mockResolvedValue([]);
      tagsDbService.createMany.mockResolvedValue([]);

      await service.onStreamTags(['cam-lobby']);
      await service.onStreamTags(['cam-lobby']);

      expect(tagsDbService.readAll).toHaveBeenCalledTimes(1);
    });

    it('logs a failed write and retries on the next report', async () => {
      tagsDbService.readAll.mockRejectedValueOnce(new Error('db down'));
      tagsDbService.readAll.mockResolvedValue([]);
      tagsDbService.createMany.mockResolvedValue([]);

      await expect(service.onStreamTags(['cam-lobby'])).resolves.toBeUndefined();
      await service.onStreamTags(['cam-lobby']);

      expect(tagsDbService.createMany).toHaveBeenCalledWith(['cam-lobby']);
    });
  });

  describe('pruneUnused', () => {
    it('removes tags no video or stream uses and notifies the UIs', async () => {
      videoDb.readAll.mockResolvedValue([{ tags: ['kept-by-video'] }]);
      streams.list.mockResolvedValue({
        count: 1,
        streams: [{ tags: ['kept-by-stream'] }],
      });

      await expect(
        service.pruneUnused([' gone ', 'kept-by-video', 'kept-by-stream', 'gone']),
      ).resolves.toEqual(['gone']);

      expect(tagsDbService.removeByNames).toHaveBeenCalledWith(['gone']);
      expect(emit).toHaveBeenCalledWith(SocketEvent.TAGS_SYNC);
    });

    it('does nothing when every candidate is still in use', async () => {
      videoDb.readAll.mockResolvedValue([{ tags: ['a'] }]);

      await expect(service.pruneUnused(['a'])).resolves.toEqual([]);

      expect(tagsDbService.removeByNames).not.toHaveBeenCalled();
      expect(emit).not.toHaveBeenCalled();
    });

    it('keeps every tag when the live streams cannot be listed', async () => {
      streams.list.mockRejectedValue(new Error('dataprep down'));

      await expect(service.pruneUnused(['a'])).resolves.toEqual([]);

      expect(tagsDbService.removeByNames).not.toHaveBeenCalled();
    });

    it('ignores streams when live streams are not deployed', async () => {
      streams.isConfigured = false;

      await expect(service.pruneUnused(['a'])).resolves.toEqual(['a']);

      expect(streams.list).not.toHaveBeenCalled();
    });

    it('re-registers a pruned stream tag when a stream reports it again', async () => {
      tagsDbService.readAll.mockResolvedValue([]);
      tagsDbService.createMany.mockResolvedValue([]);
      await service.onStreamTags(['cam']);

      await service.pruneUnused(['cam']);
      await service.onStreamTags(['cam']);

      expect(tagsDbService.createMany).toHaveBeenCalledTimes(2);
    });

    it('runs after an add that started first', async () => {
      let finishAdd: () => void = () => undefined;
      tagsDbService.readAll.mockReturnValue(
        new Promise((resolve) => {
          finishAdd = () => resolve([]);
        }) as any,
      );
      tagsDbService.createMany.mockResolvedValue([]);

      const add = service.addTags(['new']);
      const prune = service.pruneUnused(['new']);
      await Promise.resolve();
      expect(videoDb.readAll).not.toHaveBeenCalled();

      videoDb.readAll.mockResolvedValue([{ tags: ['new'] }]);
      finishAdd();
      await add;

      await expect(prune).resolves.toEqual([]);
    });

    it('prunes the tags a live stream released', async () => {
      await service.onStreamTagsReleased(['old-cam-tag']);

      expect(tagsDbService.removeByNames).toHaveBeenCalledWith(['old-cam-tag']);
    });
  });
});
