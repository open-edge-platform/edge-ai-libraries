// Copyright (C) 2025 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Module } from '@nestjs/common';
import { MulterModule } from '@nestjs/platform-express';
import { SummaryService } from './services/summary.service';
import { VideoUploadModule } from 'src/video-upload/video-upload.module';
import { StateManagerModule } from 'src/state-manager/state-manager.module';
import { SummaryController } from './controllers/summary.controller';
import { VideoSummaryService } from './services/video-summary.service';
import { SummaryVerifyService } from './services/summary-verify.service';
import { LanguageModelModule } from 'src/language-model/language-model.module';
import { DatastoreModule } from 'src/datastore/datastore.module';

@Module({
  imports: [
    VideoUploadModule,
    StateManagerModule,
    LanguageModelModule,
    DatastoreModule,
    // Uploads to POST /summary/video are saved here, as for POST /videos.
    MulterModule.registerAsync({ useFactory: () => ({ dest: './data' }) }),
  ],
  controllers: [SummaryController],
  providers: [SummaryService, VideoSummaryService, SummaryVerifyService],
})
export class SummaryModule {}
