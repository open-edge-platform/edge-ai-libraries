<!-- SPDX-FileCopyrightText: (C) 2026 Intel Corporation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Recording Cleanup

Stream Manager deletes expired recordings, frames, and clips on a configured schedule.

## Settings

Set these values in `config.json`:

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `RetentionDays` | integer | `0` | Days to keep a recording after it ends (`0` to `30`). `0` keeps finished recordings until manual deletion. Failed recordings expire after 7 days. |
| `CleanupSchedule` | string | `""` | UTC schedule with 5 values (minute, hour, day of month, month, day of week). Leave empty to turn cleanup off. |

Stream Manager does not start if either value is invalid.

## Schedule

Stream Manager always uses UTC for the schedule. Use 5 fields: minute, hour, day of month, month, and day of week. Do not use `@daily`, time zones, or seconds.

| Schedule | Runs |
| --- | --- |
| `0 3 * * *` | Every day at 03:00 UTC |
| `0 */6 * * *` | Every 6 hours |
| `0 2 * * 0` | Every Sunday at 02:00 UTC |
| `*/15 * * * *` | Every 15 minutes |

Cleanup runs only on schedule, not at startup. If a cleanup is still running at the next scheduled time, Stream Manager skips the new run.

## What cleanup deletes

Each run deletes:

- Expired recordings, frames, and clips.
- Leftover files from earlier deletes.

Cleanup never deletes:

- Active or unexpired recordings.
- Recordings currently in use (the next run deletes them).
- Recordings to free space when storage is full.

## When a recording expires

A recording expires `RetentionDays` days after it ends. Its frames and clips expire at the same time. The `expiry_ts` field shows the expiry time. If a recording does not expire, `expiry_ts` is `null`.

After a recording expires, until a cleanup run or `DELETE /records/{id}` deletes it:

- Frame, clip, and media requests (`/retrieve` and `/media`) return `404`.
- `GET /records/{id}` returns the record.
- The files use storage.

Failed recordings always expire so `error_detail` stays available before cleanup deletes them:

- If `RetentionDays` is more than `0`, failed recordings expire after `RetentionDays` days.
- If `RetentionDays` is `0`, failed recordings expire after 7 days.

## Check cleanup status

`GET /v1/status` shows the cleanup status in the `cleanup` object:

| Field | Type | Description |
| --- | --- | --- |
| `enabled` | boolean | `true` when cleanup has a schedule. `false` when cleanup is off. |
| `next_run` | date-time or `null` | The next run time in UTC. `null` when cleanup is off or stopped. The log shows why cleanup stopped. |
| `last_run` | date-time or `null` | The start time of the last completed run in UTC. `null` before the first run ends, or when cleanup is off. |
| `last_bytes_freed` | integer or `null` | The bytes of storage that the last completed run made free. `null` before the first run ends, or when cleanup is off. |

For an example response, see [Service status](./api-reference.md#service-status).

## When storage is full

Requests return `507` (`storage_full`) when recordings, frames, and clips use all of `RecordingStorageSize`. Stream Manager does not delete recordings to make space.

To make space now:

1. Find expired recordings with `GET /records?expiry_ts=<current UTC time>`.
2. Delete the expired recordings and other recordings that you do not need with `DELETE /records/{id}`.

To prevent full storage:

- Set `CleanupSchedule` if cleanup is off.
- Decrease `RetentionDays`.
- Increase `RecordingStorageSize`.

Restart Stream Manager after you change `config.json`.

## Notes and cautions

> [!CAUTION]
> Keep the system clock accurate. A clock set ahead of the real time can delete recordings early.

> [!NOTE]
> If `RetentionDays` is above `0` and `CleanupSchedule` is empty, expired files are never deleted and Stream Manager logs a startup warning. Changing `RetentionDays` applies after restart and affects only new recordings.
