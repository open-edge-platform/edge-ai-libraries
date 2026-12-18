// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Column, Entity, PrimaryColumn, UpdateDateColumn } from 'typeorm';

@Entity('app_setting')
export class AppSettingEntity {
  @PrimaryColumn({ type: 'text' })
  key: string;

  @Column('jsonb', { nullable: false, default: {} })
  value: Record<string, unknown>;

  @UpdateDateColumn({ type: 'timestamptz' })
  updatedAt?: Date;
}
