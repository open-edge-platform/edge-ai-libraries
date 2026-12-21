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
	batchSize     = 100
	sweepInterval = 24 * time.Hour
)

// MediaRemover lists and removes recording media directories.
type MediaRemover interface {
	ListMedia(ctx context.Context) (map[string]string, error)
	DeleteMediaFreed(ctx context.Context, uri string) (freed int64, err error)
	DeleteMediaIfEligibleFreed(ctx context.Context, uri string, eligible func() (bool, error)) (freed int64, deleted bool, err error)
}

// Service sweeps expired recordings and orphan media once at startup and then every sweepInterval.
type Service struct {
	metadata  storage.MetadataHandler
	media     MediaRemover
	cancel    context.CancelFunc
	done      chan struct{}
	closeOnce sync.Once
}

type sweepStats struct {
	deleted int
	freed   int64
	busy    int
	failed  int
}

// NewService starts the background cleanup. The first sweep runs immediately.
func NewService(metadata storage.MetadataHandler, media MediaRemover) *Service {
	ctx, cancel := context.WithCancel(context.Background())
	s := &Service{metadata: metadata, media: media, cancel: cancel, done: make(chan struct{})}
	go s.run(ctx)
	return s
}

// run sweeps sequentially, so a slow sweep never overlaps the next one.
func (s *Service) run(ctx context.Context) {
	defer close(s.done)
	ticker := time.NewTicker(sweepInterval)
	defer ticker.Stop()
	for {
		_, _ = s.sweep(ctx, time.Now().UTC())
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

func (s *Service) sweep(ctx context.Context, now time.Time) (freed int64, result error) {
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
		slog.Log(ctx, level, "media cleanup summary", attrs...)
	}()
	handled := make(map[string]struct{})
	result = s.expireRecordings(ctx, now, stats, handled)
	if ctx.Err() != nil {
		return stats.freed, result
	}
	directories, err := s.media.ListMedia(ctx)
	if err != nil {
		result = errors.Join(result, stats.fail(ctx, fmt.Errorf("list orphan candidates: %w", err)))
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
				result = errors.Join(result, stats.fail(ctx,
					fmt.Errorf("read recording %s for cleanup: %w", id, err), "recording_id", id, "reason", "orphan"))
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
			return errors.Join(result, stats.fail(ctx, fmt.Errorf("list expired recordings: %w", err)))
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

func (s *Service) cleanupExpired(ctx context.Context, rec model.Recording, now time.Time, stats *sweepStats) error {
	deleted, err := s.metadata.DeleteExpiredMetadata(ctx, rec.RecordingID, now)
	if err != nil {
		return stats.fail(ctx, fmt.Errorf("delete expired recording metadata %s: %w", rec.RecordingID, err),
			"recording_id", rec.RecordingID, "reason", "expired")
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
		return stats.fail(ctx, fmt.Errorf("delete expired recording media %s: %w", rec.RecordingID, err),
			"recording_id", rec.RecordingID, "reason", "expired")
	}
	stats.deleted++
	stats.freed += freed
	slog.InfoContext(ctx, "recording media deleted", "recording_id", rec.RecordingID, "reason", "expired", "bytes_freed", freed)
	return nil
}

func (s *Service) cleanupOrphan(ctx context.Context, id, uri string, stats *sweepStats) error {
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
		return stats.fail(ctx, fmt.Errorf("clean orphan media %s: %w", id, err), "recording_id", id, "reason", "orphan")
	}
	if deleted {
		stats.deleted++
		stats.freed += freed
		slog.InfoContext(ctx, "recording media deleted", "recording_id", id, "reason", "orphan", "bytes_freed", freed)
	}
	return nil
}

// fail counts and logs a failed cleanup operation and returns err. Failures caused
// by cancellation are neither counted nor logged.
func (st *sweepStats) fail(ctx context.Context, err error, attrs ...any) error {
	if ctx.Err() == nil {
		st.failed++
		slog.ErrorContext(ctx, "cleanup operation failed", append(attrs, "error", err)...)
	}
	return err
}

func (s *Service) Close() error {
	s.closeOnce.Do(func() {
		s.cancel()
		<-s.done
	})
	return nil
}
