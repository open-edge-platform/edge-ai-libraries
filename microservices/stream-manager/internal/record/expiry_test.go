// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

package record

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/storage"
)

func openStores(t *testing.T) (*storage.MetadataStore, *storage.MediaStore) {
	t.Helper()
	dir := filepath.Join(t.TempDir(), "storage")
	metadata, err := storage.OpenMetadataStore(dir)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = metadata.Close() })
	media, err := storage.OpenMediaStore(dir, 0)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = media.Close() })
	return metadata, media
}

// newTestService starts a recording service that is closed when the test ends.
func newTestService(t *testing.T, metadata storage.MetadataHandler, media storage.MediaHandler,
	retention time.Duration,
) *Service {
	t.Helper()
	svc, err := NewService(nil, metadata, media, 1, retention)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = svc.Close() })
	return svc
}

func TestRetentionSetsExpiry(t *testing.T) {
	ctx := context.Background()
	metadata, media := openStores(t)
	rec, _ := seed(t, metadata, media, "recording")
	if err := newTestService(t, metadata, media, time.Hour).Close(); err != nil {
		t.Fatal(err)
	}
	got, err := metadata.GetMetadataByRecordingID(ctx, rec.RecordingID)
	if err != nil {
		t.Fatal(err)
	}
	if got.State != "failed" || got.ExpiryTS == nil || time.Until(*got.ExpiryTS) <= 59*time.Minute {
		t.Fatalf("interrupted recording: state %s, expiry %v", got.State, got.ExpiryTS)
	}
	if _, err := NewService(nil, metadata, media, 1, -time.Hour); !errors.Is(err, ErrInvalidRequest) {
		t.Fatalf("negative retention accepted: %v", err)
	}
}

func TestExpiredRecordingCleanupIsDeferred(t *testing.T) {
	ctx := context.Background()
	metadata, media := openStores(t)
	rec, filename := seed(t, metadata, media, "ready")
	past := time.Now().Add(-time.Minute)
	rec.ExpiryTS = &past
	if _, err := metadata.UpdateMetadata(ctx, rec.RecordingID, rec); err != nil {
		t.Fatal(err)
	}

	if err := newTestService(t, metadata, media, 0).Close(); err != nil {
		t.Fatal(err)
	}
	if _, err := metadata.GetMetadataByRecordingID(ctx, rec.RecordingID); err != nil {
		t.Fatalf("record metadata was removed without the cleanup service: %v", err)
	}
	if _, err := os.Stat(filename); err != nil {
		t.Fatalf("recording media was removed without the cleanup service: %v", err)
	}
}

func TestExpiryFromEndTSAndFailedDefaults(t *testing.T) {
	hostClock := time.Date(2000, 1, 1, 0, 0, 0, 0, time.UTC)
	streamEnd := time.Date(2026, 6, 15, 12, 0, 0, 0, time.UTC)

	// Retention > 0: ready uses end_ts; failed without end_ts falls back to host clock.
	svc24h := &Service{retention: 24 * time.Hour, now: func() time.Time { return hostClock }}
	if got := svc24h.expiryTS(&streamEnd, false); got == nil || !got.Equal(streamEnd.Add(24*time.Hour)) {
		t.Fatalf("ready expiry with wrong host clock = %v, want %v", got, streamEnd.Add(24*time.Hour))
	}
	if got := svc24h.expiryTS(nil, true); got == nil || !got.Equal(hostClock.Add(24*time.Hour)) {
		t.Fatalf("failed expiry without end_ts = %v, want %v", got, hostClock.Add(24*time.Hour))
	}
	if got := svc24h.expiryTS(&streamEnd, true); got == nil || !got.Equal(streamEnd.Add(24*time.Hour)) {
		t.Fatalf("failed expiry with retention = %v, want %v", got, streamEnd.Add(24*time.Hour))
	}

	// A camera clock behind the host must not shorten retention: the host clock wins.
	cameraBehind := streamEnd.Add(-10 * 24 * time.Hour)
	svcHostLater := &Service{retention: 7 * 24 * time.Hour, now: func() time.Time { return streamEnd }}
	if got := svcHostLater.expiryTS(&cameraBehind, false); got == nil || !got.Equal(streamEnd.Add(7*24*time.Hour)) {
		t.Fatalf("ready expiry with camera clock behind = %v, want %v", got, streamEnd.Add(7*24*time.Hour))
	}

	// Retention = 0: ready has nil expiry; failed gets FailedRecordingRetention (7 days).
	svcZero := &Service{retention: 0, now: func() time.Time { return hostClock }}
	if got := svcZero.expiryTS(&streamEnd, false); got != nil {
		t.Fatalf("ready expiry with zero retention = %v, want nil", got)
	}
	if got := svcZero.expiryTS(nil, true); got == nil || !got.Equal(hostClock.Add(FailedRecordingRetention)) {
		t.Fatalf("failed expiry with zero retention = %v, want %v", got, hostClock.Add(FailedRecordingRetention))
	}
	if got := svcZero.expiryTS(&streamEnd, true); got == nil || !got.Equal(streamEnd.Add(FailedRecordingRetention)) {
		t.Fatalf("failed expiry with end_ts and zero retention = %v, want %v", got, streamEnd.Add(FailedRecordingRetention))
	}

	// recoverInterrupted applies the same failed-recording expiry rule.
	ctx := context.Background()
	metadata, media := openStores(t)
	noEnd, _ := seed(t, metadata, media, "recording")
	withEnd, _ := seed(t, metadata, media, "finalizing")
	cameraAhead := time.Now().Add(48 * time.Hour).UTC().Truncate(time.Second)
	withEnd.EndTS = &cameraAhead
	if _, err := metadata.UpdateMetadata(ctx, withEnd.RecordingID, withEnd); err != nil {
		t.Fatal(err)
	}

	before := time.Now().UTC()
	if err := newTestService(t, metadata, media, 0).Close(); err != nil {
		t.Fatal(err)
	}
	after := time.Now().UTC()

	gotNoEnd, err := metadata.GetMetadataByRecordingID(ctx, noEnd.RecordingID)
	if err != nil {
		t.Fatal(err)
	}
	if gotNoEnd.ExpiryTS == nil ||
		gotNoEnd.ExpiryTS.Before(before.Add(FailedRecordingRetention)) ||
		gotNoEnd.ExpiryTS.After(after.Add(FailedRecordingRetention)) {
		t.Fatalf("recovered recording without end_ts expiry = %v, want within [%v, %v]",
			gotNoEnd.ExpiryTS, before.Add(FailedRecordingRetention), after.Add(FailedRecordingRetention))
	}

	gotWithEnd, err := metadata.GetMetadataByRecordingID(ctx, withEnd.RecordingID)
	if err != nil {
		t.Fatal(err)
	}
	if gotWithEnd.ExpiryTS == nil || !gotWithEnd.ExpiryTS.Equal(cameraAhead.Add(FailedRecordingRetention)) {
		t.Fatalf("recovered recording with end_ts expiry = %v, want %v",
			gotWithEnd.ExpiryTS, cameraAhead.Add(FailedRecordingRetention))
	}
}
