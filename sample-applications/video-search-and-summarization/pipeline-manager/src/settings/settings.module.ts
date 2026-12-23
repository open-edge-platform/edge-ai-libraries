// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Module } from '@nestjs/common';
import { TypeOrmModule } from '@nestjs/typeorm';
import { AppSettingEntity } from './models/app-setting.entity';
import { SummaryPresetEntity } from './models/summary-preset.entity';
import { SettingsDbService } from './services/settings-db.service';
import { SettingsService } from './services/settings.service';

/**
 * Stores the operator's overrides of the deployment defaults. The HTTP API is
 * served by AppController (`/app/settings`) next to `/app/config`, because the
 * factory values come from services that themselves depend on this module.
 */
@Module({
  imports: [TypeOrmModule.forFeature([AppSettingEntity, SummaryPresetEntity])],
  providers: [SettingsDbService, SettingsService],
  exports: [SettingsService],
})
export class SettingsModule {}
