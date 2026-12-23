// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  BadRequestException,
  Controller,
  Delete,
  Get,
  NotFoundException,
  Param,
} from '@nestjs/common';
import { TagsService } from '../services/tags.service';
import { TagsDbService } from '../services/tags-db.service';
import {
  ApiNotFoundResponse,
  ApiOkResponse,
  ApiOperation,
  ApiParam,
  ApiTags,
} from '@nestjs/swagger';

@ApiTags('Tags')
@Controller('tags')
export class TagsController {
  constructor(
    private $tags: TagsService,
    private $tagsDB: TagsDbService,
  ) {}

  @Get('')
  @ApiOperation({ summary: 'Get all tags' })
  @ApiOkResponse({ description: 'Returns a list of all tags', type: [String] })
  async getTags(): Promise<string[]> {
    return this.$tagsDB.readAll().then((tags) => tags.map((tag) => tag.tag));
  }

  @Delete(':tag')
  @ApiOperation({ summary: 'Remove a tag from the tag list' })
  @ApiParam({
    name: 'tag',
    type: 'string',
    description:
      'Tag name as returned by GET /tags (URL-encoded). A numeric internal tag ID is also accepted when no tag has that name.',
  })
  @ApiOkResponse({ description: 'Tag removed from the tag list' })
  @ApiNotFoundResponse({ description: 'Tag not found' })
  async removeTag(@Param('tag') tag: string): Promise<{ tag: string }> {
    const name = (tag ?? '').trim();
    if (!name) {
      throw new BadRequestException('Tag is required');
    }

    let removedName: string | null = null;
    if ((await this.$tagsDB.removeByNames([name])) > 0) {
      removedName = name;
    } else if (/^\d+$/.test(name)) {
      const removed = await this.$tagsDB.remove(Number(name));
      removedName = removed?.tag ?? null;
    }

    if (removedName === null) {
      throw new NotFoundException('Tag not found');
    }
    this.$tags.notifyChanged();
    return { tag: removedName };
  }
}
