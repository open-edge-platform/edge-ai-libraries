// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

// Package cleanup removes expired and orphaned recording media.
package cleanup

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"sync"
	"time"

	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/model"
	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/storage"
)

const (
	batchSize        = 100
	maxSummaryErrors = 10
)

// minimumClock is the earliest wall-clock time allowed for scheduled cleanup runs.
var minimumClock = time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)

// MediaRemover lists and removes recording media directories.
type MediaRemover interface {
	ListMedia(ctx context.Context) (map[string]string, error)
	DeleteMediaFreed(ctx context.Context, uri string) (freed int64, err error)
	DeleteMediaIfEligibleFreed(ctx context.Context, uri string, eligible func() (bool, error)) (freed int64, deleted bool, err error)
}

// Status reports the scheduled cleanup state and the most recent completed run.
type Status struct {
	Enabled        bool       `json:"enabled"`
	NextRun        *time.Time `json:"next_run"`
	LastRun        *time.Time `json:"last_run"`
	LastBytesFreed *int64     `json:"last_bytes_freed"`
}

type Service struct {
	metadata  storage.MetadataHandler
	media     MediaRemover
	schedule  Schedule
	cancel    context.CancelFunc
	done      chan struct{}
	closeOnce sync.Once

	mu             sync.Mutex
	enabled        bool
	nextRun        *time.Time
	lastRun        *time.Time
	lastBytesFreed *int64
}

type sweepStats struct {
	deleted int
	freed   int64
	busy    int
	failed  int
}

// NewService starts scheduled cleanup using a 5-field UTC CRON expression.
// An empty schedule disables scheduled cleanup.
func NewService(metadata storage.MetadataHandler, media MediaRemover, schedule string) (*Service, error) {
	if schedule == "" {
		done := make(chan struct{})
		close(done)
		return &Service{
			metadata: metadata,
			media:    media,
			cancel:   func() {},
			done:     done,
		}, nil
	}
	sched, err := ParseSchedule(schedule)
	if err != nil {
		return nil, err
	}
	next, err := sched.Next(time.Now().UTC())
	if err != nil {
		return nil, fmt.Errorf("find first cleanup run: %w", err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	nextCopy := next
	s := &Service{
		metadata: metadata,
		media:    media,
		schedule: sched,
		cancel:   cancel,
		done:     make(chan struct{}),
		enabled:  true,
		nextRun:  &nextCopy,
	}
	go s.run(ctx, next)
	return s, nil
}

// Status returns the current cleanup schedule status and last run summary.
func (s *Service) Status() Status {
	s.mu.Lock()
	defer s.mu.Unlock()
	return Status{
		Enabled:        s.enabled,
		NextRun:        copyTimePtr(s.nextRun),
		LastRun:        copyTimePtr(s.lastRun),
		LastBytesFreed: copyInt64Ptr(s.lastBytesFreed),
	}
}

func copyTimePtr(v *time.Time) *time.Time {
	if v == nil {
		return nil
	}
	c := v.UTC()
	return &c
}

func copyInt64Ptr(v *int64) *int64 {
	if v == nil {
		return nil
	}
	c := *v
	return &c
}

func (s *Service) run(ctx context.Context, next time.Time) {
	defer close(s.done)
	timer := time.NewTimer(time.Until(next))
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-timer.C:
		}
		started := time.Now().UTC()
		var lastRun *time.Time
		var lastBytesFreed *int64
		var missed time.Time
		var err error
		if started.Before(minimumClock) {
			slog.WarnContext(ctx, "skipping cleanup run: system clock is earlier than minimum date",
				"now", started, "minimum_clock", minimumClock)
			next, _, err = s.nextAfter(next, started)
		} else {
			freed, _ := s.runSweep(ctx, started)
			if ctx.Err() != nil {
				return
			}
			lastRun, lastBytesFreed = &started, &freed
			next, missed, err = s.nextAfter(next, time.Now().UTC())
		}
		if err != nil {
			slog.ErrorContext(ctx, "stopping scheduled cleanup: cannot find next run time", "error", err)
			s.updateStatus(nil, lastRun, lastBytesFreed)
			return
		}
		switch {
		case missed.IsZero():
		case started.Before(missed):
			slog.WarnContext(ctx, "cleanup run overlapped scheduled time; skipping missed schedule",
				"missed_run", missed, "next_run", next)
		default:
			slog.WarnContext(ctx, "cleanup run started late; skipping missed schedule",
				"started", started, "missed_run", missed, "next_run", next)
		}
		s.updateStatus(&next, lastRun, lastBytesFreed)
		timer.Reset(time.Until(next))
	}
}

// nextAfter returns the scheduled time that follows previous, or the first one
// after now when that time has already passed. missed is the passed time, or zero.
func (s *Service) nextAfter(previous, now time.Time) (next, missed time.Time, err error) {
	next, err = s.schedule.Next(previous)
	if err != nil || now.Before(next) {
		return next, time.Time{}, err
	}
	missed = next
	next, err = s.schedule.Next(now)
	return next, missed, err
}

// updateStatus stores the next run time (nil when scheduling stopped) and,
// when lastRun is not nil, the completed run summary in one update.
func (s *Service) updateStatus(next, lastRun *time.Time, lastBytesFreed *int64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.nextRun = copyTimePtr(next)
	if lastRun != nil {
		s.lastRun, s.lastBytesFreed = lastRun, lastBytesFreed
	}
}

func (s *Service) sweep(ctx context.Context, now time.Time) error {
	_, err := s.runSweep(ctx, now)
	return err
}

func (s *Service) runSweep(ctx context.Context, now time.Time) (freed int64, result error) {
	started := time.Now()
	stats := &sweepStats{}
	defer func() {
		freed = stats.freed
		level, status := slog.LevelInfo, "completed"
		if ctx.Err() != nil {
			status = "cancelled"
		} else if result != nil {
			level, status = slog.LevelError, "failed"
		}
		if stats.failed > 0 {
			level = slog.LevelError
		}
		attrs := []any{
			"status", status, "duration", time.Since(started),
			"deleted_recordings", stats.deleted,
			"bytes_freed", stats.freed,
			"busy_skips", stats.busy, "failed_operations", stats.failed,
		}
		if result != nil {
			attrs = append(attrs, "error", boundError(result, maxSummaryErrors))
		}
		slog.Log(ctx, level, "media cleanup summary", attrs...)
	}()
	handled := make(map[string]struct{})
	result = s.expireRecordings(ctx, now, stats, handled)
	if ctx.Err() != nil {
		return stats.freed, result
	}
	directories, err := s.media.ListMedia(ctx)
	if err != nil {
		if u, ok := err.(interface{ Unwrap() []error }); ok {
			subErrs := u.Unwrap()
			if ctx.Err() == nil {
				stats.failed += len(subErrs)
			}
			for _, sub := range subErrs {
				result = errors.Join(result, fmt.Errorf("list orphan candidates: %w", sub))
			}
		} else {
			if ctx.Err() == nil {
				stats.failed++
			}
			result = errors.Join(result, fmt.Errorf("list orphan candidates: %w", err))
		}
	}
	if ctx.Err() == nil {
		for id, uri := range directories {
			if err := ctx.Err(); err != nil {
				return stats.freed, errors.Join(result, err)
			}
			if _, ok := handled[id]; ok {
				continue
			}
			if _, err := s.metadata.GetMetadataByRecordingID(ctx, id); err == nil {
				continue
			} else if !errors.Is(err, storage.ErrNotFound) {
				if ctx.Err() == nil {
					stats.failed++
				}
				result = errors.Join(result, fmt.Errorf("read recording %s for cleanup: %w", id, err))
				continue
			}
			result = errors.Join(result, s.cleanupOrphan(ctx, id, uri, stats))
		}
	}
	return stats.freed, result
}

func (s *Service) expireRecordings(ctx context.Context, now time.Time, stats *sweepStats, handled map[string]struct{}) error {
	var result error
	cursor := ""
	for {
		records, next, err := s.metadata.ListMetadata(ctx,
			model.RecordingFilter{ExpiryTS: now, Limit: batchSize, Cursor: cursor})
		if err != nil {
			if ctx.Err() == nil {
				stats.failed++
			}
			return errors.Join(result, fmt.Errorf("list expired recordings: %w", err))
		}
		for _, rec := range records {
			if err := ctx.Err(); err != nil {
				return errors.Join(result, err)
			}
			handled[rec.RecordingID] = struct{}{}
			result = errors.Join(result, s.cleanupExpired(ctx, rec, now, stats))
		}
		if next == "" {
			return result
		}
		cursor = next
	}
}

func (s *Service) cleanupExpired(ctx context.Context, rec model.Recording, now time.Time, stats *sweepStats) (result error) {
	defer func() {
		if result != nil && ctx.Err() == nil {
			stats.failed++
		}
	}()
	deleted, err := s.metadata.DeleteExpiredMetadata(ctx, rec.RecordingID, now)
	if err != nil {
		return fmt.Errorf("delete expired recording metadata %s: %w", rec.RecordingID, err)
	}
	if !deleted {
		return nil
	}
	freed, err := s.media.DeleteMediaFreed(ctx, rec.RecordingPath)
	if errors.Is(err, storage.ErrMediaBusy) {
		stats.busy++
		return nil
	}
	if err != nil {
		return fmt.Errorf("delete expired recording media %s: %w", rec.RecordingID, err)
	}
	stats.deleted++
	stats.freed += freed
	slog.InfoContext(ctx, "recording media deleted", "recording_id", rec.RecordingID, "reason", "expired", "bytes_freed", freed)
	return nil
}

func (s *Service) cleanupOrphan(ctx context.Context, id, uri string, stats *sweepStats) (result error) {
	defer func() {
		if result != nil && ctx.Err() == nil {
			stats.failed++
		}
	}()
	freed, deleted, err := s.media.DeleteMediaIfEligibleFreed(ctx, uri, func() (bool, error) {
		_, err := s.metadata.GetMetadataByRecordingID(ctx, id)
		if errors.Is(err, storage.ErrNotFound) {
			return true, nil
		}
		if err != nil {
			return false, fmt.Errorf("read recording %s for cleanup: %w", id, err)
		}
		return false, nil
	})
	if errors.Is(err, storage.ErrMediaBusy) {
		stats.busy++
		return nil
	}
	if err != nil {
		return fmt.Errorf("clean orphan media %s: %w", id, err)
	}
	if deleted {
		stats.deleted++
		stats.freed += freed
		slog.InfoContext(ctx, "recording media deleted", "recording_id", id, "reason", "orphan", "bytes_freed", freed)
	}
	return nil
}

func boundError(err error, limit int) error {
	if err == nil {
		return nil
	}
	var flat []error
	var flatten func(error)
	flatten = func(e error) {
		if e == nil {
			return
		}
		if joined, ok := e.(interface{ Unwrap() []error }); ok {
			for _, sub := range joined.Unwrap() {
				flatten(sub)
			}
			return
		}
		flat = append(flat, e)
	}
	flatten(err)
	if len(flat) > limit {
		flat = flat[:limit]
	}
	if len(flat) == 1 {
		return flat[0]
	}
	return errors.Join(flat...)
}

func (s *Service) Close() error {
	s.closeOnce.Do(func() {
		s.cancel()
		<-s.done
	})
	return nil
}
