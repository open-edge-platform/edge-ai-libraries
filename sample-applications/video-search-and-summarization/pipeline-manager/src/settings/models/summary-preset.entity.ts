// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { Column, CreateDateColumn, Entity, PrimaryColumn } from 'typeorm';
import { SummaryPresetValues } from './settings.model';

@Entity('summary_preset')
export class SummaryPresetEntity {
  @PrimaryColumn({ type: 'text' })
  id: string;

  @Column({ type: 'text', nullable: false })
  name: string;

  @Column('jsonb', { nullable: false })
  values: SummaryPresetValues;

  @CreateDateColumn({ type: 'timestamptz' })
  createdAt?: Date;
}
