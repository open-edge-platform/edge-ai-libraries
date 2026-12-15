// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { BadRequestException, NotFoundException } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { EVAMPipelines } from 'src/evam/models/evam.model';
import { SettingsService } from './settings.service';
import { SettingsDbService } from './settings-db.service';

describe('SettingsService', () => {
  let db: jest.Mocked<
    Pick<
      SettingsDbService,
      | 'readSetting'
      | 'writeSetting'
      | 'readPresets'
      | 'createPreset'
      | 'removePreset'
    >
  >;
  let service: SettingsService;

  const build = (multiFrame: number | string = 12) => {
    const config = {
      get: jest.fn().mockReturnValue(multiFrame),
    } as unknown as ConfigService;
    service = new SettingsService(db as unknown as SettingsDbService, config);
    service.registerFactory(() => ({
      framePrompt: 'Describe the frames',
      produceFinalSummary: true,
    }));
  };

  beforeEach(() => {
    db = {
      readSetting: jest.fn().mockResolvedValue(null),
      writeSetting: jest
        .fn()
        .mockImplementation((key: string, value: Record<string, unknown>) =>
          Promise.resolve({ key, value, updatedAt: new Date('2026-01-02') }),
        ),
      readPresets: jest.fn().mockResolvedValue([]),
      createPreset: jest
        .fn()
        .mockImplementation((id: string, name: string, values: unknown) =>
          Promise.resolve({ id, name, values, createdAt: new Date() }),
        ),
      removePreset: jest.fn().mockResolvedValue(true),
    };
    build();
  });

  it('merges registered factory values over the base defaults', () => {
    const view = service.view();
    expect(view.factory.framePrompt).toBe('Describe the frames');
    expect(view.values.chunkDuration).toBe(18);
    expect(view.overrides).toEqual({});
    expect(view.limits.multiFrame).toBe(12);
  });

  it('stores only values that differ from the factory default', async () => {
    const view = await service.update({
      chunkDuration: 20,
      samplingFrame: 6,
      framePrompt: 'Describe the frames',
      searchAutoRefresh: false,
    });

    expect(db.writeSetting).toHaveBeenCalledWith('defaults', {
      chunkDuration: 20,
      searchAutoRefresh: false,
    });
    expect(view.overrides).toEqual({
      chunkDuration: 20,
      searchAutoRefresh: false,
    });
    expect(view.values.chunkDuration).toBe(20);
    expect(view.updatedAt).toBe(new Date('2026-01-02').toISOString());
    expect(service.getOverride('searchAutoRefresh')).toBe(false);
  });

  it.each([
    [{ unknownKey: 1 }, /Unknown settings/],
    [{ chunkDuration: 1 }, /chunkDuration/],
    [{ chunkDuration: 7.5 }, /chunkDuration/],
    [{ samplingFrame: '4' }, /samplingFrame/],
    [{ samplingFrame: 10, frameOverlap: 4 }, /at most 12/],
    [{ produceFinalSummary: 'yes' }, /produceFinalSummary/],
    [{ framePrompt: '   ' }, /framePrompt/],
    [{ evamPipeline: 'nope' }, /evamPipeline/],
    [{ searchMinPeakScore: 1.5 }, /searchMinPeakScore/],
    [{ searchMaxResults: 21 }, /searchMaxResults/],
    [[1, 2], /object/],
  ])('rejects %j', async (input, message) => {
    await expect(service.update(input)).rejects.toThrow(message);
    expect(db.writeSetting).not.toHaveBeenCalled();
  });

  it('reset clears every override', async () => {
    await service.update({ chunkDuration: 20 });
    const view = await service.reset();
    expect(view.overrides).toEqual({});
    expect(db.writeSetting).toHaveBeenLastCalledWith('defaults', {});
  });

  it('loads saved overrides at start-up and drops ones that are no longer valid', async () => {
    db.readSetting.mockResolvedValue({
      key: 'defaults',
      value: { chunkDuration: 30, samplingFrame: 40 },
      updatedAt: new Date('2026-01-01'),
    });
    await service.onModuleInit();
    expect(service.getOverrides()).toEqual({ chunkDuration: 30 });
  });

  it('keeps running on deployment defaults when the saved settings cannot be read', async () => {
    db.readSetting.mockRejectedValue(new Error('db down'));
    await service.onModuleInit();
    expect(service.getOverrides()).toEqual({});
  });

  describe('presets', () => {
    it('lists built-in presets first, fitted to the frame limit', async () => {
      build(4);
      db.readPresets.mockResolvedValue([
        {
          id: 'p1',
          name: 'Mine',
          values: {
            chunkDuration: 12,
            samplingFrame: 3,
            frameOverlap: 1,
            evamPipeline: EVAMPipelines.BASIC_INGESTION,
          },
          createdAt: new Date('2026-01-03'),
        },
      ]);

      const presets = await service.listPresets();
      expect(presets.map((p) => p.name)).toEqual([
        'Faster',
        'Balanced',
        'Detailed',
        'Mine',
      ]);
      expect(presets.find((p) => p.name === 'Detailed')!.samplingFrame).toBe(
        4,
      );
      expect(presets[3]).toMatchObject({
        id: 'p1',
        builtIn: false,
        frameOverlap: 1,
      });
    });

    it('saves a valid preset with a trimmed name', async () => {
      const preset = await service.createPreset({
        name: '  Night  ',
        chunkDuration: 12,
        samplingFrame: 4,
        frameOverlap: 0,
        evamPipeline: EVAMPipelines.OBJECT_DETECTION,
      });
      expect(preset).toMatchObject({
        name: 'Night',
        builtIn: false,
        chunkDuration: 12,
      });
      expect(db.createPreset).toHaveBeenCalledWith(
        expect.any(String),
        'Night',
        {
          chunkDuration: 12,
          samplingFrame: 4,
          frameOverlap: 0,
          evamPipeline: EVAMPipelines.OBJECT_DETECTION,
        },
      );
    });

    it.each([
      [
        {
          name: '',
          chunkDuration: 12,
          samplingFrame: 4,
          frameOverlap: 0,
          evamPipeline: 'object_detection',
        },
        /name/,
      ],
      [
        {
          name: 'balanced',
          chunkDuration: 12,
          samplingFrame: 4,
          frameOverlap: 0,
          evamPipeline: 'object_detection',
        },
        /already exists/,
      ],
      [
        {
          name: 'X',
          chunkDuration: 12,
          samplingFrame: 4,
          evamPipeline: 'object_detection',
        },
        /Missing settings: frameOverlap/,
      ],
      [
        {
          name: 'X',
          chunkDuration: 12,
          samplingFrame: 4,
          frameOverlap: 0,
          evamPipeline: 'object_detection',
          framePrompt: 'x',
        },
        /Unknown settings/,
      ],
    ])('rejects preset %j', async (input, message) => {
      await expect(service.createPreset(input)).rejects.toThrow(message);
      expect(db.createPreset).not.toHaveBeenCalled();
    });

    it('refuses to delete built-in presets and reports unknown ids', async () => {
      await expect(
        service.removePreset('builtin-faster'),
      ).rejects.toBeInstanceOf(BadRequestException);
      db.removePreset.mockResolvedValue(false);
      await expect(service.removePreset('missing')).rejects.toBeInstanceOf(
        NotFoundException,
      );
    });
  });
});
