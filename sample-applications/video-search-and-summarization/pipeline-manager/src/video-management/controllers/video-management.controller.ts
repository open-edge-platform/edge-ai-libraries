// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  BadRequestException,
  Body,
  Controller,
  Delete,
  Param,
  Patch,
} from '@nestjs/common';
import {
  ApiBadRequestResponse,
  ApiBody,
  ApiConflictResponse,
  ApiNotFoundResponse,
  ApiOkResponse,
  ApiOperation,
  ApiParam,
  ApiTags,
} from '@nestjs/swagger';
import { mapDataPrepError } from 'src/data-prep/data-prep-error';
import {
  VIDEO_NAME_MAX_LENGTH,
  VIDEO_TAG_MAX_LENGTH,
  VIDEO_TAGS_MAX_COUNT,
  VideoDeleteRO,
  VideoUpdateDTO,
  VideoUpdateRO,
} from '../models/video-management.model';
import { VideoManagementService } from '../services/video-management.service';

@ApiTags('Video')
@Controller('videos')
export class VideoManagementController {
  constructor(private $videoManagement: VideoManagementService) {}

  /** Validate and normalise a `PATCH /videos/:videoId` body. */
  static parseUpdate(body: unknown): VideoUpdateDTO {
    if (!body || typeof body !== 'object' || Array.isArray(body)) {
      throw new BadRequestException('Body must be a JSON object');
    }
    const { name, tags, ...unknown } = body as Record<string, unknown>;

    const unknownKeys = Object.keys(unknown);
    if (unknownKeys.length > 0) {
      throw new BadRequestException(
        `Unknown field(s): ${unknownKeys.join(', ')}`,
      );
    }
    if (name === undefined && tags === undefined) {
      throw new BadRequestException('Provide name and/or tags');
    }

    const update: VideoUpdateDTO = {};

    if (name !== undefined) {
      const trimmed = typeof name === 'string' ? name.trim() : '';
      if (!trimmed || trimmed.length > VIDEO_NAME_MAX_LENGTH) {
        throw new BadRequestException(
          `name must be a non-empty string of at most ${VIDEO_NAME_MAX_LENGTH} characters`,
        );
      }
      update.name = trimmed;
    }

    if (tags !== undefined) {
      if (
        !Array.isArray(tags) ||
        !tags.every((tag) => typeof tag === 'string')
      ) {
        throw new BadRequestException('tags must be an array of strings');
      }
      const normalized = Array.from(
        new Set(
          (tags as string[])
            .map((tag) => tag.trim())
            .filter((tag) => tag.length > 0),
        ),
      );
      if (normalized.length > VIDEO_TAGS_MAX_COUNT) {
        throw new BadRequestException(
          `A video can have at most ${VIDEO_TAGS_MAX_COUNT} tags`,
        );
      }
      if (normalized.some((tag) => tag.length > VIDEO_TAG_MAX_LENGTH)) {
        throw new BadRequestException(
          `Each tag can have at most ${VIDEO_TAG_MAX_LENGTH} characters`,
        );
      }
      update.tags = normalized;
    }

    return update;
  }

  @Patch(':videoId')
  @ApiOperation({
    summary: 'Rename a video and/or replace its tags',
    description:
      'Tags replace the current list. When search is enabled and the tags ' +
      'change, the tags stored on the video embeddings are updated too, so ' +
      'tag filters in search stay correct. New tags are added to `GET /tags`; ' +
      'tags no video or live stream uses any more are removed from it.',
  })
  @ApiParam({ name: 'videoId', type: String, description: 'ID of the video' })
  @ApiBody({
    schema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        name: {
          type: 'string',
          maxLength: VIDEO_NAME_MAX_LENGTH,
          example: 'Parking lot, north camera',
        },
        tags: {
          type: 'array',
          maxItems: VIDEO_TAGS_MAX_COUNT,
          items: { type: 'string', maxLength: VIDEO_TAG_MAX_LENGTH },
          example: ['parking', 'north'],
        },
      },
    },
  })
  @ApiOkResponse({
    description:
      'Returns `{ video, updatedEmbeddings }`, the updated video and how many embeddings had their tags rewritten',
  })
  @ApiBadRequestResponse({ description: 'Invalid body' })
  @ApiNotFoundResponse({ description: 'Video not found' })
  @ApiConflictResponse({
    description: 'Tags cannot change while the video is being processed',
  })
  async updateVideo(
    @Param('videoId') videoId: string,
    @Body() body: unknown,
  ): Promise<VideoUpdateRO> {
    const update = VideoManagementController.parseUpdate(body);
    try {
      return await this.$videoManagement.updateVideo(videoId, update);
    } catch (error) {
      throw mapDataPrepError(
        error,
        'update the video tags in the search index',
      );
    }
  }

  @Delete(':videoId')
  @ApiOperation({
    summary: 'Delete a video, its embeddings and its summaries',
    description:
      'Refused with 409 while a summary or search-embedding job for the ' +
      'video is running. When search is enabled the stored file and the ' +
      'embeddings are deleted through data-prep. Its tags leave `GET /tags` ' +
      'unless another video or a live stream uses them.',
  })
  @ApiParam({ name: 'videoId', type: String, description: 'ID of the video' })
  @ApiOkResponse({
    description:
      'Returns `{ videoId, deletedSummaryIds }`, the summaries deleted with the video',
  })
  @ApiNotFoundResponse({ description: 'Video not found' })
  @ApiConflictResponse({
    description:
      'A summary or search-embedding job is running; `activeSummaryIds` lists running summaries',
  })
  async deleteVideo(@Param('videoId') videoId: string): Promise<VideoDeleteRO> {
    try {
      return await this.$videoManagement.deleteVideo(videoId);
    } catch (error) {
      throw mapDataPrepError(error, 'delete the video');
    }
  }
}
