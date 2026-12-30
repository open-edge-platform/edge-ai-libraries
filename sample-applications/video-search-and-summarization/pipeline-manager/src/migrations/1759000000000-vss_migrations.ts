// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { MigrationInterface, QueryRunner, Table } from 'typeorm';

/** Saved UI/pipeline defaults and user summary presets. */
export class VssMigrations1759000000000 implements MigrationInterface {
  public async up(queryRunner: QueryRunner): Promise<void> {
    await queryRunner.createTable(
      new Table({
        name: 'app_setting',
        columns: [
          { name: 'key', type: 'text', isPrimary: true },
          { name: 'value', type: 'jsonb', default: "'{}'" },
          { name: 'updatedAt', type: 'timestamptz', default: 'now()' },
        ],
      }),
      true,
    );
    await queryRunner.createTable(
      new Table({
        name: 'summary_preset',
        columns: [
          { name: 'id', type: 'text', isPrimary: true },
          { name: 'name', type: 'text' },
          { name: 'values', type: 'jsonb' },
          { name: 'createdAt', type: 'timestamptz', default: 'now()' },
        ],
      }),
      true,
    );
  }

  public async down(queryRunner: QueryRunner): Promise<void> {
    await queryRunner.dropTable('summary_preset', true);
    await queryRunner.dropTable('app_setting', true);
  }
}
