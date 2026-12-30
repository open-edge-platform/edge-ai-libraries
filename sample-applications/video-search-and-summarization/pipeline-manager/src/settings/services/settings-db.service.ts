// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Injectable } from '@nestjs/common';
import { InjectRepository } from '@nestjs/typeorm';
import { Repository } from 'typeorm';
import { AppSettingEntity } from '../models/app-setting.entity';
import { SummaryPresetEntity } from '../models/summary-preset.entity';
import { SummaryPresetValues } from '../models/settings.model';

@Injectable()
export class SettingsDbService {
  constructor(
    @InjectRepository(AppSettingEntity)
    private settingRepo: Repository<AppSettingEntity>,
    @InjectRepository(SummaryPresetEntity)
    private presetRepo: Repository<SummaryPresetEntity>,
  ) {}

  async readSetting(key: string): Promise<AppSettingEntity | null> {
    return (await this.settingRepo.findOne({ where: { key } })) ?? null;
  }

  async writeSetting(
    key: string,
    value: Record<string, unknown>,
  ): Promise<AppSettingEntity> {
    return await this.settingRepo.save(this.settingRepo.create({ key, value }));
  }

  async readPresets(): Promise<SummaryPresetEntity[]> {
    return await this.presetRepo.find({ order: { createdAt: 'ASC' } });
  }

  async createPreset(
    id: string,
    name: string,
    values: SummaryPresetValues,
  ): Promise<SummaryPresetEntity> {
    return await this.presetRepo.save(
      this.presetRepo.create({ id, name, values }),
    );
  }

  async removePreset(id: string): Promise<boolean> {
    const res = await this.presetRepo.delete({ id });
    return (res.affected ?? 0) > 0;
  }
}
