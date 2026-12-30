// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
// state.service imports uuid, whose ESM-only build Jest cannot load.
jest.mock('uuid', () => ({ v4: jest.fn() }));

import {
  BadGatewayException,
  BadRequestException,
  NotFoundException,
} from '@nestjs/common';
import { Test, TestingModule } from '@nestjs/testing';
import { AxiosError, AxiosResponse } from 'axios';
import { VideoManagementService } from '../services/video-management.service';
import { VideoManagementController } from './video-management.controller';

describe('VideoManagementController', () => {
  let controller: VideoManagementController;
  const $videoManagement = { updateVideo: jest.fn(), deleteVideo: jest.fn() };

  beforeEach(async () => {
    jest.clearAllMocks();
    const module: TestingModule = await Test.createTestingModule({
      controllers: [VideoManagementController],
      providers: [
        { provide: VideoManagementService, useValue: $videoManagement },
      ],
    }).compile();
    controller = module.get(VideoManagementController);
  });

  describe('parseUpdate', () => {
    it('trims the name and normalises tags', () => {
      expect(
        VideoManagementController.parseUpdate({
          name: '  Lobby  ',
          tags: [' a ', 'a', '', 'b'],
        }),
      ).toEqual({ name: 'Lobby', tags: ['a', 'b'] });
    });

    it('accepts an empty tag list (clears tags)', () => {
      expect(VideoManagementController.parseUpdate({ tags: [] })).toEqual({
        tags: [],
      });
    });

    it.each([
      ['a non-object body', ['x']],
      ['an empty body', {}],
      ['an unknown field', { name: 'x', url: 'y' }],
      ['a blank name', { name: '   ' }],
      ['a non-string name', { name: 5 }],
      ['a too-long name', { name: 'x'.repeat(256) }],
      ['tags as a string', { tags: 'a,b' }],
      ['a non-string tag', { tags: ['a', 1] }],
      [
        'too many tags',
        { tags: Array.from({ length: 101 }, (_, i) => `t${i}`) },
      ],
      ['a too-long tag', { tags: ['x'.repeat(257)] }],
    ])('rejects %s', (_label, body) => {
      expect(() => VideoManagementController.parseUpdate(body)).toThrow(
        BadRequestException,
      );
    });
  });

  it('passes the parsed update to the service', async () => {
    $videoManagement.updateVideo.mockResolvedValue({ updatedEmbeddings: 0 });

    await controller.updateVideo('v1', { tags: [' a '] });

    expect($videoManagement.updateVideo).toHaveBeenCalledWith('v1', {
      tags: ['a'],
    });
  });

  it('maps a data-prep failure to 502', async () => {
    $videoManagement.deleteVideo.mockRejectedValue(
      new AxiosError('failed', '500', undefined, undefined, {
        status: 500,
        data: { detail: 'vector db down' },
      } as AxiosResponse),
    );

    await expect(controller.deleteVideo('v1')).rejects.toBeInstanceOf(
      BadGatewayException,
    );
  });

  it('passes HTTP errors from the service through', async () => {
    $videoManagement.deleteVideo.mockRejectedValue(
      new NotFoundException('Video not found'),
    );

    await expect(controller.deleteVideo('v1')).rejects.toBeInstanceOf(
      NotFoundException,
    );
  });
});
