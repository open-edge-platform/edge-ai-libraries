// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { BadRequestException, NotFoundException } from '@nestjs/common';
import { Test, TestingModule } from '@nestjs/testing';
import { TagsController } from './tags.controller';
import { TagsService } from '../services/tags.service';
import { TagsDbService } from '../services/tags-db.service';

describe('TagsController', () => {
  let controller: TagsController;
  let tagsService: jest.Mocked<TagsService>;
  let tagsDbService: jest.Mocked<TagsDbService>;

  beforeEach(async () => {
    const tagsServiceMock = {
      create: jest.fn(),
      findAll: jest.fn(),
      findOne: jest.fn(),
      update: jest.fn(),
      remove: jest.fn(),
      notifyChanged: jest.fn(),
    };

    const tagsDbServiceMock = {
      create: jest.fn(),
      createMany: jest.fn(),
      readAll: jest.fn(),
      read: jest.fn(),
      remove: jest.fn(),
      removeByNames: jest.fn(),
    };

    const module: TestingModule = await Test.createTestingModule({
      controllers: [TagsController],
      providers: [
        { provide: TagsService, useValue: tagsServiceMock },
        { provide: TagsDbService, useValue: tagsDbServiceMock },
      ],
    }).compile();

    controller = module.get<TagsController>(TagsController);
    tagsService = module.get(TagsService) as jest.Mocked<TagsService>;
    tagsDbService = module.get(TagsDbService) as jest.Mocked<TagsDbService>;
  });

  it('should be defined', () => {
    expect(controller).toBeDefined();
  });

  describe('removeTag', () => {
    it('removes a tag by name and tells clients to reload tags', async () => {
      tagsDbService.removeByNames.mockResolvedValue(1);

      await expect(controller.removeTag(' old ')).resolves.toEqual({ tag: 'old' });
      expect(tagsDbService.removeByNames).toHaveBeenCalledWith(['old']);
      expect(tagsDbService.remove).not.toHaveBeenCalled();
      expect(tagsService.notifyChanged).toHaveBeenCalledTimes(1);
    });

    it('falls back to the numeric tag ID when no tag has that name', async () => {
      tagsDbService.removeByNames.mockResolvedValue(0);
      tagsDbService.remove.mockResolvedValue({ dbId: 7, tag: 'dock' } as never);

      await expect(controller.removeTag('7')).resolves.toEqual({ tag: 'dock' });
      expect(tagsDbService.remove).toHaveBeenCalledWith(7);
      expect(tagsService.notifyChanged).toHaveBeenCalledTimes(1);
    });

    it('returns 404 and does not notify when the tag does not exist', async () => {
      tagsDbService.removeByNames.mockResolvedValue(0);
      tagsDbService.remove.mockResolvedValue(null);

      await expect(controller.removeTag('99')).rejects.toThrow(NotFoundException);
      await expect(controller.removeTag('missing')).rejects.toThrow(NotFoundException);
      expect(tagsDbService.remove).toHaveBeenCalledTimes(1);
      expect(tagsService.notifyChanged).not.toHaveBeenCalled();
    });

    it('rejects an empty tag', async () => {
      await expect(controller.removeTag('  ')).rejects.toThrow(BadRequestException);
    });
  });
});
