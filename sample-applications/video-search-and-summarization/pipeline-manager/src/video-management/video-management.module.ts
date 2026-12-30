// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Module } from '@nestjs/common';
import { DataPrepModule } from 'src/data-prep/data-prep.module';
import { DatastoreModule } from 'src/datastore/datastore.module';
import { FeaturesModule } from 'src/features/features.module';
import { StateManagerModule } from 'src/state-manager/state-manager.module';
import { VideoUploadModule } from 'src/video-upload/video-upload.module';
import { VideoManagementController } from './controllers/video-management.controller';
import { VideoManagementService } from './services/video-management.service';

/** `PATCH` and `DELETE /videos/:videoId`: editing and deleting library videos. */
@Module({
  imports: [
    VideoUploadModule,
    StateManagerModule,
    DataPrepModule,
    DatastoreModule,
    FeaturesModule,
  ],
  controllers: [VideoManagementController],
  providers: [VideoManagementService],
})
export class VideoManagementModule {}
