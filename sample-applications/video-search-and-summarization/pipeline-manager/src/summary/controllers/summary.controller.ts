// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import {
  BadRequestException,
  Body,
  Controller,
  Delete,
  Get,
  InternalServerErrorException,
  HttpStatus,
  NotFoundException,
  Param,
  Post,
  Query,
  Res,
  UploadedFile,
  UseInterceptors,
} from '@nestjs/common';
import { FileInterceptor } from '@nestjs/platform-express';
import type { Response } from 'express';
import {
  FRAME_WIDTH_MAX,
  FRAME_WIDTH_MIN,
  SummaryPipelineDTO,
  SummaryPipelineDTOSwagger,
  SummaryPipelinRO,
  SummaryPipelineROSwagger,
} from '../models/summary-pipeline.model';
import { VideoService } from 'src/video-upload/services/video.service';
import { Video } from 'src/video-upload/models/video.model';
import { AppConfigService } from 'src/video-upload/services/app-config.service';
import { StateService } from 'src/state-manager/services/state.service';
import { State } from 'src/state-manager/models/state.model';
import {
  ApiAcceptedResponse,
  ApiBadGatewayResponse,
  ApiNotFoundResponse,
  ApiBadRequestResponse,
  ApiBody,
  ApiConsumes,
  ApiCreatedResponse,
  ApiOkResponse,
  ApiOperation,
  ApiParam,
  ApiQuery,
  ApiServiceUnavailableResponse,
  ApiTags,
  ApiUnprocessableEntityResponse,
  ApiUnsupportedMediaTypeResponse,
} from '@nestjs/swagger';
import { mp4FileFilter } from 'src/video-upload/mp4-upload.filter';
import { UiService } from 'src/state-manager/services/ui.service';
import { EVAMPipelines } from 'src/evam/models/evam.model';
import { SummaryService } from '../services/summary.service';
import {
  parseBoolean,
  parseInteger,
  VideoSummaryService,
} from '../services/video-summary.service';
import {
  VIDEO_SUMMARY_LIMITS,
  VideoSummaryDTO,
  VideoSummaryDTOSwagger,
  VideoSummaryRO,
  VideoSummaryROSwagger,
} from '../models/video-summary.model';
import {
  SummaryVerifyDTO,
  SummaryVerifyDTOSwagger,
  SummaryVerifyRO,
  SummaryVerifyROSwagger,
  SUMMARY_VERIFY_LIMITS,
} from '../models/summary-verify.model';
import { SummaryVerifyService } from '../services/summary-verify.service';

@ApiTags('Summary')
@Controller('summary')
export class SummaryController {
  constructor(
    private $video: VideoService,
    private $appConfig: AppConfigService,
    private $state: StateService,
    private $ui: UiService,
    private $summary: SummaryService,
    private $videoSummary: VideoSummaryService,
    private $verify: SummaryVerifyService,
  ) {}

  @Get('')
  @ApiOperation({ summary: 'Get all summary states' })
  @ApiOkResponse({ description: 'Get all summary states raw' })
  getSummary(): State[] {
    return this.$state.fetchAll();
  }

  @Get('ui')
  @ApiOperation({ summary: 'Get summary list for UI' })
  @ApiOkResponse({
    description: 'Get a list of summary states in UI-friendly format',
  })
  getSummaryList() {
    const states = this.$state.fetchAll();
    const uiStates = states.map((curr) => this.$ui.getUiState(curr.stateId));
    return uiStates;
  }

  @Get(':stateId')
  @ApiOperation({ summary: 'Get summary state by ID' })
  @ApiParam({
    name: 'stateId',
    required: true,
    description: 'ID of the summary state',
  })
  @ApiOkResponse({ description: 'Get UI Friendly summary state by ID' })
  getSummaryById(@Param() params: { stateId: string }) {
    return this.$ui.getUiState(params.stateId);
  }

  @Get(':stateId/raw')
  @ApiOperation({ summary: 'Get raw summary state by ID' })
  @ApiParam({
    name: 'stateId',
    required: true,
    description: 'ID of the summary state to fetch raw data',
  })
  @ApiOkResponse({ description: 'Get raw summary state data by ID' })
  getSummaryRawById(@Param() params: { stateId: string }) {
    return this.$state.fetch(params.stateId);
  }

  @Post('')
  @ApiOperation({ summary: 'Start a video summary pipeline' })
  @ApiBody({ type: SummaryPipelineDTOSwagger })
  @ApiCreatedResponse({
    description: 'Summary pipeline started',
    type: SummaryPipelineROSwagger,
  })
  async startSummaryPipeline(
    @Body() reqBody: SummaryPipelineDTO,
  ): Promise<SummaryPipelinRO> {
    const { videoId } = reqBody;

    let video: Video | null = null;

    if (!reqBody.title) {
      throw new BadRequestException('Title is required');
    }

    if (videoId) {
      video = await this.$video.getVideo(videoId);

      if (!video) {
        throw new NotFoundException('Video not found');
      }
    }

    const { frameWidth } = reqBody.sampling;
    if (
      frameWidth !== undefined &&
      frameWidth !== null &&
      !(
        Number.isInteger(frameWidth) &&
        frameWidth >= FRAME_WIDTH_MIN &&
        frameWidth <= FRAME_WIDTH_MAX
      )
    ) {
      throw new BadRequestException(
        `sampling.frameWidth must be an integer from ${FRAME_WIDTH_MIN} to ${FRAME_WIDTH_MAX}.`,
      );
    }

    const systemConfig = this.$appConfig.systemConfig();

    // An explicit 0 must win over a saved non-zero default overlap.
    if (
      reqBody.sampling.frameOverlap !== undefined &&
      reqBody.sampling.frameOverlap !== null
    ) {
      systemConfig.frameOverlap = reqBody.sampling.frameOverlap;
    }

    if (reqBody.sampling.multiFrame) {
      if (reqBody.sampling.multiFrame > +systemConfig.multiFrame) {
        throw new BadRequestException(
          `Current Maximum Supported Batch Size is ${systemConfig.multiFrame}.`,
        );
      }

      const actualMultiFrame =
        systemConfig.frameOverlap + reqBody.sampling.samplingFrame;

      if (actualMultiFrame !== reqBody.sampling.multiFrame) {
        throw new BadRequestException('Multi frame mismatch');
      }

      systemConfig.multiFrame = actualMultiFrame;
    } else {
      const actualMultiFrame =
        systemConfig.frameOverlap + reqBody.sampling.samplingFrame;
      systemConfig.multiFrame = actualMultiFrame;
    }

    // An omitted pipeline falls back to the saved setting, then the factory default.
    const requestedPipeline = reqBody.evam?.evamPipeline;
    if (requestedPipeline) {
      if (!Object.values(EVAMPipelines).includes(requestedPipeline)) {
        throw new BadRequestException(
          `Unknown EVAM pipeline. Use one of: ${Object.values(EVAMPipelines).join(', ')}.`,
        );
      }
      systemConfig.evamPipeline = requestedPipeline;
    } else if (!systemConfig.evamPipeline) {
      throw new BadRequestException('Evam pipeline not found');
    }

    // Setup Prompt checks
    if (reqBody.prompts) {
      if (reqBody.prompts.framePrompt) {
        systemConfig.framePrompt = reqBody.prompts.framePrompt;
      }
      if (reqBody.prompts.summaryMapPrompt) {
        systemConfig.summaryMapPrompt = reqBody.prompts.summaryMapPrompt;
      }
      if (reqBody.prompts.summaryReducePrompt) {
        systemConfig.summaryReducePrompt = reqBody.prompts.summaryReducePrompt;
      }
      if (reqBody.prompts.summarySinglePrompt) {
        systemConfig.summarySinglePrompt = reqBody.prompts.summarySinglePrompt;
      }
      if (reqBody.prompts.audioSummaryMapPrompt) {
        systemConfig.audioSummaryMapPrompt =
          reqBody.prompts.audioSummaryMapPrompt;
      }
      if (reqBody.prompts.audioSummaryReducePrompt) {
        systemConfig.audioSummaryReducePrompt =
          reqBody.prompts.audioSummaryReducePrompt;
      }
      if (reqBody.prompts.audioSummarySinglePrompt) {
        systemConfig.audioSummarySinglePrompt =
          reqBody.prompts.audioSummarySinglePrompt;
      }
    }

    // Setup Audio Checks
    if (reqBody.audio && reqBody.audio.audioModel) {
      systemConfig.audioModel = reqBody.audio.audioModel;
      systemConfig.audioUseFullTranscriptSummary =
        reqBody.audio.useFullTranscriptSummary ??
        systemConfig.audioUseFullTranscriptSummary;
    }

    // Setup Final Summary Flag
    if (reqBody.produceFinalSummary !== undefined) {
      systemConfig.produceFinalSummary = reqBody.produceFinalSummary;
    }

    let stateId: string | null = null;

    if (video) {
      const state = await this.$state.create(
        video,
        reqBody.title,
        systemConfig,
        reqBody.sampling,
      );
      stateId = state.stateId;
    }

    if (!stateId) {
      throw new InternalServerErrorException('State creation failed');
    }

    return { summaryPipelineId: stateId };
  }

  @Post('video')
  @ApiOperation({
    summary: 'Summarize a video in one pass with a single API call',
    description:
      'One-pass summarization: upload an MP4 (multipart field "video") or pass the videoId of an ' +
      'uploaded video, and get its summary back from this one request, with no separate upload, ' +
      'POST /summary and polling steps. It uses the video modality of the VLM: each chunk is sent ' +
      'in one request as a short video (a video_url frame array of samplingFrame frames from every ' +
      'chunkDuration seconds) that the model processes in one pass, instead of one image per frame, ' +
      'which is much faster. The audio transcript is added and the ' +
      'chunk descriptions are merged into a final summary. With wait=true the summary is returned ' +
      'in the response; either way the run is stored as a summary state, so it also appears in ' +
      'GET /summary/ui and the UI. Requires a VLM server that accepts video input (OVMS 2026.5 or ' +
      'later); its errors are returned to the caller as-is.',
  })
  @ApiConsumes('multipart/form-data', 'application/json')
  @ApiBody({ type: VideoSummaryDTOSwagger })
  @ApiQuery({
    name: 'wait',
    required: false,
    type: Boolean,
    description: 'Wait for the summary and return it in the response',
  })
  @ApiQuery({
    name: 'timeoutSeconds',
    required: false,
    type: Number,
    description: `Seconds to wait when wait=true (1-${VIDEO_SUMMARY_LIMITS.waitTimeoutMax}, default ${VIDEO_SUMMARY_LIMITS.waitTimeoutDefault})`,
  })
  @ApiCreatedResponse({
    description:
      'Summary queued, or with wait=true, the completed summary and per-chunk descriptions',
    type: VideoSummaryROSwagger,
  })
  @ApiAcceptedResponse({
    description:
      'wait=true and the timeout passed; poll GET /summary/{summaryPipelineId}',
    type: VideoSummaryROSwagger,
  })
  @ApiBadRequestResponse({
    description:
      'Invalid request, or the VLM server rejected the video input (its status and message are returned)',
  })
  @ApiNotFoundResponse({
    description:
      'No video with this videoId, or the summary was deleted while waiting',
  })
  @ApiUnsupportedMediaTypeResponse({
    description: 'The uploaded file is not an MP4 (.mp4)',
  })
  @ApiUnprocessableEntityResponse({
    description: 'The uploaded MP4 is not streamable',
  })
  @ApiServiceUnavailableResponse({
    description: 'includeAudio is true but audio transcription is unavailable',
  })
  @ApiBadGatewayResponse({ description: 'The VLM or summary step failed' })
  @UseInterceptors(FileInterceptor('video', { fileFilter: mp4FileFilter }))
  async summarizeVideo(
    @UploadedFile() file: Express.Multer.File | undefined,
    @Body() reqBody: VideoSummaryDTO,
    @Query('wait') wait: string | undefined,
    @Query('timeoutSeconds') timeoutSeconds: string | undefined,
    @Res({ passthrough: true }) res: Response,
  ): Promise<VideoSummaryRO> {
    let shouldWait = false;
    let timeout = VIDEO_SUMMARY_LIMITS.waitTimeoutDefault;
    try {
      shouldWait = parseBoolean(wait, 'wait', false);
      timeout = parseInteger(
        timeoutSeconds,
        'timeoutSeconds',
        1,
        VIDEO_SUMMARY_LIMITS.waitTimeoutMax,
        VIDEO_SUMMARY_LIMITS.waitTimeoutDefault,
      );
    } catch (error) {
      await this.$videoSummary.discardUpload(file);
      throw error;
    }

    const state = await this.$videoSummary.start(file, reqBody ?? {});

    if (!shouldWait) {
      return this.$videoSummary.result(state);
    }

    const result = await this.$videoSummary.waitForResult(
      state.stateId,
      timeout,
    );
    if (result.status !== 'complete') {
      res.status(HttpStatus.ACCEPTED);
    }
    return result;
  }

  @Post(':stateId/verify')
  @ApiOperation({
    summary: 'Cross-check segment captions of an existing summary',
    description:
      'Re-captions segments of an existing summary from the exact frames it stored, and returns ' +
      'each new caption next to the stored one, so an agent or reviewer can cross-check a chunk ' +
      'summary. Segments are selected by time (startSeconds/endSeconds, matching the segment ' +
      'times in the summary timeline). mode "video" sends each segment\'s frames to the VLM as ' +
      'one video_url frame array (video modality); mode "image" sends them as separate images. ' +
      'The prompt, transcript and detected objects default to what the summary run used. ' +
      `Runs synchronously, one VLM request per segment, at most ${SUMMARY_VERIFY_LIMITS.maxSegments} ` +
      'segments per request. Nothing is stored and the summary is not changed. VLM server errors ' +
      'are returned to the caller as-is.',
  })
  @ApiParam({
    name: 'stateId',
    required: true,
    description: 'Summary state ID (summaryPipelineId)',
  })
  @ApiBody({ type: SummaryVerifyDTOSwagger, required: false })
  @ApiCreatedResponse({
    description: 'New and stored captions for each selected segment',
    type: SummaryVerifyROSwagger,
  })
  @ApiBadRequestResponse({
    description:
      'Invalid request, too many segments, or the VLM server rejected the input (its status and message are returned)',
  })
  @ApiNotFoundResponse({
    description:
      'No summary with this ID, or no captioned segment in the requested range',
  })
  @ApiBadGatewayResponse({ description: 'The VLM request failed' })
  async verifySummary(
    @Param('stateId') stateId: string,
    @Body() reqBody: SummaryVerifyDTO,
  ): Promise<SummaryVerifyRO> {
    return this.$verify.verify(stateId, reqBody);
  }

  @Delete(':stateId')
  @ApiOperation({ summary: 'Delete a summary state' })
  @ApiParam({
    name: 'stateId',
    required: true,
    description: 'ID of the summary state to delete',
  })
  @ApiOkResponse({ description: 'Summary state deleted' })
  async deleteSummaryById(@Param() params: { stateId: string }) {
    const { stateId } = params;

    if (!this.$state.exists(stateId)) {
      throw new NotFoundException('State not found');
    }

    await this.$summary.removeSummary(stateId);

    return { message: 'State deleted successfully' };
  }
}
