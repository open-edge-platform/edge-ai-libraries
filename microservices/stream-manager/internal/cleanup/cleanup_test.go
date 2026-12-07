// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

package cleanup

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"

	"github.com/google/uuid"

	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/model"
	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/retrieve"
	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/storage"
)

func TestSweepSummary(t *testing.T) {
	for _, tc := range []struct {
		name       string
		status     string
		level      string
		deleted    int
		bytesFreed int64
		busy       int
		failed     int
	}{
		{name: "empty", status: "completed", level: "INFO"},
		{name: "deletions", status: "completed", level: "INFO", deleted: 2, bytesFreed: int64(2*len("source") + len("derived"))},
		{name: "busy", status: "completed", level: "INFO", busy: 1},
		{name: "media failure", status: "failed", level: "ERROR", failed: 1},
		{name: "metadata failure", status: "failed", level: "ERROR", failed: 1},
		{name: "cancelled", status: "cancelled", level: "INFO"},
		{name: "failure then cancellation", status: "cancelled", level: "ERROR", failed: 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			e := newTestEnv(t)
			ctx := context.Background()
			now := time.Now()
			switch tc.name {
			case "deletions":
				rec, _ := e.seed(t, &now)
				e.derived(t, rec, now)
				orphan, _ := e.seed(t, nil)
				if err := e.metadata.DeleteMetadata(ctx, orphan.RecordingID); err != nil {
					t.Fatal(err)
				}
				e.seed(t, nil)
			case "busy":
				rec, _ := e.seed(t, &now)
				release, err := e.media.AcquireMedia(ctx, rec.RecordingPath)
				if err != nil {
					t.Fatal(err)
				}
				defer release()
			case "media failure":
				e.seed(t, &now)
				e.media.deleteErr = errors.New("disk unavailable")
			case "metadata failure":
				e.seed(t, &now)
				e.metadata.deleteErr = errors.New("database unavailable")
			case "cancelled":
				cancelled, cancel := context.WithCancel(ctx)
				cancel()
				ctx = cancelled
			case "failure then cancellation":
				e.seed(t, &now)
				e.media.deleteErr = errors.New("disk unavailable")
				cancelled, cancel := context.WithCancel(ctx)
				defer cancel()
				ctx = cancelled
				e.media.beforeList = cancel
			}

			var output bytes.Buffer
			previous := slog.Default()
			slog.SetDefault(slog.New(slog.NewJSONHandler(&output, nil)))
			defer slog.SetDefault(previous)

			_, err := e.service.sweep(ctx, now)
			if (err != nil) != (tc.failed > 0 || tc.status == "cancelled") {
				t.Fatalf("unexpected sweep error: %v", err)
			}
			type logSummary struct {
				Message     string `json:"msg"`
				Level       string `json:"level"`
				Status      string `json:"status"`
				Duration    *int64 `json:"duration"`
				Deleted     int    `json:"deleted_recordings"`
				BytesFreed  *int64 `json:"bytes_freed"`
				Busy        int    `json:"busy_skips"`
				Failed      int    `json:"failed_operations"`
				Error       string `json:"error"`
				RecordingID string `json:"recording_id"`
				Reason      string `json:"reason"`
			}
			var summary logSummary
			var deletions []logSummary
			rawLogs := output.String()
			decoder := json.NewDecoder(&output)
			summaries := 0
			for {
				var entry logSummary
				if err := decoder.Decode(&entry); errors.Is(err, io.EOF) {
					break
				} else if err != nil {
					t.Fatal(err)
				}
				switch entry.Message {
				case "media cleanup summary":
					summary = entry
					summaries++
				case "recording media deleted":
					deletions = append(deletions, entry)
				}
			}
			if tc.name == "deletions" {
				if len(deletions) != 2 {
					t.Fatalf("expected 2 per-recording deletion logs, got %d", len(deletions))
				}
				reasons := make(map[string]int64)
				for _, d := range deletions {
					if d.Level != "INFO" || d.RecordingID == "" || d.BytesFreed == nil {
						t.Fatalf("invalid deletion log entry: %+v", d)
					}
					reasons[d.Reason] = *d.BytesFreed
				}
				if reasons["expired"] != int64(len("source")+len("derived")) || reasons["orphan"] != int64(len("source")) {
					t.Fatalf("unexpected deletion log reasons/bytes: %+v", reasons)
				}
				if strings.Contains(rawLogs, "file://") || strings.Contains(rawLogs, os.TempDir()) {
					t.Fatalf("deletion logs exposed file path: %s", rawLogs)
				}
			} else if len(deletions) != 0 {
				t.Fatalf("expected 0 deletion logs for %q, got %d", tc.name, len(deletions))
			}
			if summaries != 1 {
				t.Fatalf("expected exactly one summary log, got %d", summaries)
			}
			if summary.Message != "media cleanup summary" || summary.Level != tc.level ||
				summary.Status != tc.status || summary.Deleted != tc.deleted ||
				summary.BytesFreed == nil || *summary.BytesFreed != tc.bytesFreed ||
				summary.Busy != tc.busy || summary.Failed != tc.failed {
				t.Fatalf("unexpected summary: %+v", summary)
			}
			if summary.Duration == nil || *summary.Duration < 0 {
				t.Fatalf("invalid duration: %v", summary.Duration)
			}
			if (summary.Error != "") != (err != nil) {
				t.Fatalf("summary error %q does not match sweep error %v", summary.Error, err)
			}
			if tc.name == "failure then cancellation" && !errors.Is(err, e.media.deleteErr) {
				t.Fatalf("original failure was lost: %v", err)
			}
			if tc.name == "cancelled" {
				if e.media.listCalls != 0 {
					t.Fatalf("ListMedia called %d times on cancelled context, want 0", e.media.listCalls)
				}
				if got := strings.Count(summary.Error, context.Canceled.Error()); got != 1 {
					t.Fatalf("expected 1 cancellation message, got %d in %q", got, summary.Error)
				}
			}
		})
	}
}

type testMedia struct {
	*storage.MediaStore
	deleteErr     error
	beforeDelete  func()
	beforeList    func()
	listCalls     int
	eligibleCalls int
}

func (m *testMedia) ListMedia(ctx context.Context) (map[string]string, error) {
	m.listCalls++
	if m.beforeList != nil {
		m.beforeList()
	}
	return m.MediaStore.ListMedia(ctx)
}

func (m *testMedia) DeleteMediaFreed(ctx context.Context, uri string) (int64, error) {
	if m.beforeDelete != nil {
		m.beforeDelete()
	}
	if m.deleteErr != nil {
		return 0, m.deleteErr
	}
	return m.MediaStore.DeleteMediaFreed(ctx, uri)
}

func (m *testMedia) DeleteMediaIfEligibleFreed(ctx context.Context, uri string, eligible func() (bool, error)) (int64, bool, error) {
	m.eligibleCalls++
	if m.beforeDelete != nil {
		m.beforeDelete()
	}
	if m.deleteErr != nil {
		return 0, false, m.deleteErr
	}
	return m.MediaStore.DeleteMediaIfEligibleFreed(ctx, uri, eligible)
}

type testMetadata struct {
	*storage.MetadataStore
	deleteErr error
	readErr   error
}

func (m *testMetadata) DeleteMetadata(ctx context.Context, id string) error {
	if m.deleteErr != nil {
		return m.deleteErr
	}
	return m.MetadataStore.DeleteMetadata(ctx, id)
}

func (m *testMetadata) DeleteExpiredMetadata(ctx context.Context, id string, now time.Time) (bool, error) {
	if m.deleteErr != nil {
		return false, m.deleteErr
	}
	return m.MetadataStore.DeleteExpiredMetadata(ctx, id, now)
}

func (m *testMetadata) GetMetadataByRecordingID(ctx context.Context, id string) (model.Recording, error) {
	if m.readErr != nil {
		return model.Recording{}, m.readErr
	}
	return m.MetadataStore.GetMetadataByRecordingID(ctx, id)
}

type testEnv struct {
	service  *Service
	metadata *testMetadata
	media    *testMedia
}

func newTestEnv(t *testing.T) testEnv {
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
	e := testEnv{metadata: &testMetadata{MetadataStore: metadata}, media: &testMedia{MediaStore: media}}
	e.service = &Service{metadata: e.metadata, media: e.media}
	return e
}

func (e testEnv) seed(t *testing.T, expiry *time.Time) (model.Recording, string) {
	t.Helper()
	ctx := context.Background()
	id := uuid.NewString()
	file, uri, err := e.media.PrepareMedia(ctx, id)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(file, []byte("source"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := e.media.PutMedia(ctx, uri); err != nil {
		t.Fatal(err)
	}
	end := time.Now()
	rec, err := e.metadata.CreateMetadata(ctx, model.Recording{
		RecordingID: id, SensorID: "cleanup-test", State: "ready", RecordingPath: uri,
		StartTS: end.Add(-time.Minute), EndTS: &end, CreationTS: end, ExpiryTS: expiry,
	})
	if err != nil {
		t.Fatal(err)
	}
	return rec, file
}

func (e testEnv) derived(t *testing.T, rec model.Recording, mtime time.Time) string {
	t.Helper()
	path, _, err := e.media.PutDerived(context.Background(), rec.RecordingPath, "frame-0.png", func(path string) error {
		return os.WriteFile(path, []byte("derived"), 0o600)
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Chtimes(path, mtime, mtime); err != nil {
		t.Fatal(err)
	}
	return path
}

func (e testEnv) assertDerivedAvailable(t *testing.T, id string) {
	t.Helper()
	svc, err := retrieve.NewService(e.metadata, e.media)
	if err != nil {
		t.Fatal(err)
	}
	file, info, err := svc.OpenMedia(context.Background(), id, "frame-0.png")
	if err != nil {
		t.Fatalf("derived URL is no longer available: %v", err)
	}
	data, readErr := io.ReadAll(file)
	if err := errors.Join(readErr, file.Close()); err != nil {
		t.Fatal(err)
	}
	if string(data) != "derived" || info.ExpiryTS != nil {
		t.Fatalf("derived content or lifetime changed: %q %+v", data, info)
	}
}

func TestCleanupProtectsRecordingCreation(t *testing.T) {
	ctx := context.Background()
	e := newTestEnv(t)
	now := time.Now()
	filename, uri, release, err := e.media.PrepareMediaWithLease(ctx, uuid.NewString())
	if err != nil {
		t.Fatal(err)
	}
	defer release()
	if _, err := e.service.sweep(ctx, now); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Dir(filename)); err != nil {
		t.Fatalf("creation gap was mistaken for an orphan: %v", err)
	}
	if err := os.WriteFile(filename, []byte("source"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := e.media.PutMedia(ctx, uri); err != nil {
		t.Fatal(err)
	}
	if _, err := e.service.sweep(ctx, now); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filename); err != nil {
		t.Fatalf("unfinished recording source was deleted: %v", err)
	}
	release()
	if _, err := e.service.sweep(ctx, now); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Dir(filename)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("abandoned recording directory was not cleaned: %v", err)
	}
	for _, state := range []string{"recording", "finalizing"} {
		rec, file := e.seed(t, &now)
		rec.State = state
		if _, err := e.metadata.UpdateMetadata(ctx, rec.RecordingID, rec); err != nil {
			t.Fatal(err)
		}
		if _, err := e.service.sweep(ctx, now); err != nil {
			t.Fatal(err)
		}
		if _, err := os.Stat(file); err != nil {
			t.Fatalf("active %s recording was removed: %v", state, err)
		}
	}
}

func TestLegacyDerivedOrphanRemovedAfterRestart(t *testing.T) {
	ctx := context.Background()
	e := newTestEnv(t)
	now := time.Now()
	rec, filename := e.seed(t, nil)
	e.derived(t, rec, now.Add(-48*time.Hour))
	if err := os.Remove(filename); err != nil {
		t.Fatal(err)
	}
	if err := e.metadata.DeleteMetadata(ctx, rec.RecordingID); err != nil {
		t.Fatal(err)
	}
	if err := errors.Join(e.media.Close(), e.metadata.Close()); err != nil {
		t.Fatal(err)
	}
	dir := filepath.Dir(filepath.Dir(filename))
	metadata, err := storage.OpenMetadataStore(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = metadata.Close() }()
	media, err := storage.OpenMediaStore(dir, 0)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = media.Close() }()
	reopened := testEnv{
		metadata: &testMetadata{MetadataStore: metadata},
		media:    &testMedia{MediaStore: media},
		service:  &Service{metadata: metadata, media: media},
	}
	if _, err := reopened.service.sweep(ctx, now.Add(30*24*time.Hour)); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Dir(filename)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("legacy derived-only orphan remained: %v", err)
	}
	if got := media.UsedBytes(); got != 0 {
		t.Fatalf("legacy derived quota was not reclaimed: %d", got)
	}
}

func TestCleanupRechecksOrphanCandidate(t *testing.T) {
	e := newTestEnv(t)
	ctx := context.Background()
	now := time.Now()
	id := uuid.NewString()
	filename, uri, release, err := e.media.PrepareMediaWithLease(ctx, id)
	if err != nil {
		t.Fatal(err)
	}
	defer release()
	e.media.beforeDelete = func() {
		e.media.beforeDelete = nil
		if err := os.WriteFile(filename, []byte("source"), 0o600); err != nil {
			t.Fatal(err)
		}
		if _, _, err := e.media.PutMedia(ctx, uri); err != nil {
			t.Fatal(err)
		}
		future := now.Add(time.Hour)
		_, err := e.metadata.CreateMetadata(ctx, model.Recording{
			RecordingID: id, SensorID: "cleanup-test", State: "ready",
			RecordingPath: uri, StartTS: now.Add(-time.Minute),
			EndTS: &now, CreationTS: now, ExpiryTS: &future,
		})
		if err != nil {
			t.Fatal(err)
		}
		release()
	}
	if _, err := e.service.sweep(ctx, now); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filename); err != nil {
		t.Fatalf("newly completed recording source was deleted: %v", err)
	}
	if _, err := e.metadata.GetMetadataByRecordingID(ctx, id); err != nil {
		t.Fatalf("newly completed recording metadata was deleted: %v", err)
	}
}

func TestCleanupExpiryAndQuota(t *testing.T) {
	ctx := context.Background()
	e := newTestEnv(t)
	now := time.Now()
	var expired []model.Recording
	for range batchSize + 5 {
		rec, _ := e.seed(t, &now)
		e.derived(t, rec, now)
		expired = append(expired, rec)
	}
	future := now.Add(time.Hour)
	kept, keptFile := e.seed(t, &future)
	staleDerived := e.derived(t, kept, now.Add(-time.Hour))
	forever, foreverFile := e.seed(t, nil)
	freshDerived := e.derived(t, forever, now)
	orphan, orphanFile := e.seed(t, nil)
	e.derived(t, orphan, now)
	if err := e.metadata.DeleteMetadata(ctx, orphan.RecordingID); err != nil {
		t.Fatal(err)
	}
	if _, err := e.service.sweep(ctx, now); err != nil {
		t.Fatal(err)
	}
	for _, rec := range expired {
		if _, err := e.metadata.GetMetadataByRecordingID(ctx, rec.RecordingID); !errors.Is(err, storage.ErrNotFound) {
			t.Fatalf("expired row remained: %v", err)
		}
		if _, err := e.media.OpenMedia(ctx, rec.RecordingPath); !errors.Is(err, os.ErrNotExist) {
			t.Fatalf("expired source remained: %v", err)
		}
		if _, err := e.media.OpenDerived(ctx, rec.RecordingPath, "frame-0.png"); !errors.Is(err, os.ErrNotExist) {
			t.Fatalf("expired derived media remained: %v", err)
		}
	}
	for _, path := range []string{keptFile, foreverFile, freshDerived, staleDerived} {
		if _, err := os.Stat(path); err != nil {
			t.Fatalf("unexpired media removed: %s: %v", path, err)
		}
	}
	if _, err := os.Stat(filepath.Dir(orphanFile)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("orphan directory remained: %v", err)
	}
	wantUsage := 2 * int64(len("source")+len("derived"))
	if got := e.media.UsedBytes(); got != wantUsage {
		t.Fatalf("expired and orphan quota not reclaimed: got %d, want %d", got, wantUsage)
	}
	if _, err := e.service.sweep(ctx, now.Add(7*24*time.Hour)); err != nil {
		t.Fatal(err)
	}
	e.assertDerivedAvailable(t, forever.RecordingID)
	if got := e.media.UsedBytes(); got != int64(len("source")+len("derived")) {
		t.Fatalf("unexpired quota changed: %d", got)
	}
}

func TestCleanupRetries(t *testing.T) {
	ctx := context.Background()
	e := newTestEnv(t)
	now := time.Now()

	// Check 1: metadata delete failure leaves both row and media intact for retry.
	expired, filename := e.seed(t, &now)
	derived := e.derived(t, expired, now)
	forever, _ := e.seed(t, nil)
	keptDerived := e.derived(t, forever, now.Add(-48*time.Hour))

	e.metadata.deleteErr = errors.New("metadata unavailable")
	if _, err := e.service.sweep(ctx, now); !errors.Is(err, e.metadata.deleteErr) {
		t.Fatalf("metadata failure not reported: %v", err)
	}
	if _, err := e.metadata.GetMetadataByRecordingID(ctx, expired.RecordingID); err != nil {
		t.Fatalf("metadata lost after metadata delete failure: %v", err)
	}
	for _, path := range []string{filename, derived} {
		if _, err := os.Stat(path); err != nil {
			t.Fatalf("media removed after metadata delete failure: %v", err)
		}
	}
	e.metadata.deleteErr = nil

	// Check 2: busy media lease deletes the expired row first; media stays as an
	// orphan and is removed on the next sweep once the lease is released.
	release, err := e.media.AcquireMedia(ctx, expired.RecordingPath)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := e.service.sweep(ctx, now); err != nil {
		t.Fatal(err)
	}
	if _, err := e.metadata.GetMetadataByRecordingID(ctx, expired.RecordingID); !errors.Is(err, storage.ErrNotFound) {
		t.Fatalf("busy expired recording metadata remained: %v", err)
	}
	for _, path := range []string{filename, derived} {
		if _, err := os.Stat(path); err != nil {
			t.Fatalf("busy media removed before lease release: %v", err)
		}
	}
	release()
	if _, err := e.service.sweep(ctx, now); err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{filename, derived} {
		if _, err := os.Stat(path); !errors.Is(err, os.ErrNotExist) {
			t.Fatalf("orphan media remained after lease release: %v", err)
		}
	}

	// Check 3: media delete failure deletes the expired row first; media stays as
	// an orphan and is removed on the next sweep once the failure clears.
	expired2, filename2 := e.seed(t, &now)
	derived2 := e.derived(t, expired2, now)
	e.media.deleteErr = errors.New("media unavailable")
	if _, err := e.service.sweep(ctx, now); !errors.Is(err, e.media.deleteErr) {
		t.Fatalf("media failure not reported: %v", err)
	}
	if _, err := e.metadata.GetMetadataByRecordingID(ctx, expired2.RecordingID); !errors.Is(err, storage.ErrNotFound) {
		t.Fatalf("expired row remained after media failure: %v", err)
	}
	for _, path := range []string{filename2, derived2} {
		if _, err := os.Stat(path); err != nil {
			t.Fatalf("media removed during failing delete: %v", err)
		}
	}
	e.media.deleteErr = nil
	if _, err := e.service.sweep(ctx, now); err != nil {
		t.Fatal(err)
	}
	if _, err := e.metadata.GetMetadataByRecordingID(ctx, expired2.RecordingID); !errors.Is(err, storage.ErrNotFound) {
		t.Fatalf("deleted row reappeared: %v", err)
	}
	if _, err := os.Stat(filename2); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("expired source remained: %v", err)
	}
	if _, err := os.Stat(derived2); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("expired derived media remained: %v", err)
	}
	if _, err := os.Stat(keptDerived); err != nil {
		t.Fatalf("old derived media was removed: %v", err)
	}

	// Check 4: orphan pass strictly requires no row, never deleting an expired row directly.
	expired3, filename3 := e.seed(t, &now)
	if err := e.service.cleanupOrphan(ctx, expired3.RecordingID, expired3.RecordingPath, &sweepStats{}); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filename3); err != nil {
		t.Fatalf("orphan pass deleted media for existing expired row: %v", err)
	}

	// Check 5: cleanupExpired skips ineligible rows (recording, finalizing, future expiry).
	future := now.Add(time.Hour)
	for _, tc := range []struct {
		state  string
		expiry *time.Time
	}{
		{"recording", &now},
		{"finalizing", &now},
		{"ready", &future},
	} {
		rec, file := e.seed(t, tc.expiry)
		rec.State = tc.state
		if _, err := e.metadata.UpdateMetadata(ctx, rec.RecordingID, rec); err != nil {
			t.Fatal(err)
		}
		stats := &sweepStats{}
		if err := e.service.cleanupExpired(ctx, rec, now, stats); err != nil {
			t.Fatal(err)
		}
		if stats.deleted != 0 || stats.failed != 0 {
			t.Fatalf("ineligible %s recording modified stats: %+v", tc.state, stats)
		}
		if _, err := os.Stat(file); err != nil {
			t.Fatalf("ineligible %s media removed: %v", tc.state, err)
		}
	}
}

func TestOrphanCleanupFailsClosed(t *testing.T) {
	e := newTestEnv(t)
	rec, filename := e.seed(t, nil)
	e.metadata.readErr = errors.New("metadata unavailable")
	if _, err := e.service.sweep(context.Background(), time.Now()); !errors.Is(err, e.metadata.readErr) {
		t.Fatalf("lookup error not reported: %v", err)
	}
	if _, err := os.Stat(filename); err != nil {
		t.Fatalf("lookup failure deleted media: %v", err)
	}
	e.metadata.readErr = nil
	if _, err := e.metadata.GetMetadataByRecordingID(context.Background(), rec.RecordingID); err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := e.service.sweep(ctx, time.Now()); !errors.Is(err, context.Canceled) {
		t.Fatalf("cancellation not reported: %v", err)
	}
}

func TestOrphanPassSkipsKnownRecordingsBeforeLock(t *testing.T) {
	e := newTestEnv(t)
	ctx := context.Background()
	now := time.Now()

	leased, _ := e.seed(t, nil)
	release, err := e.media.AcquireMedia(ctx, leased.RecordingPath)
	if err != nil {
		t.Fatal(err)
	}
	defer release()

	future := now.Add(time.Hour)
	e.seed(t, &future)

	if _, err := e.service.sweep(ctx, now); err != nil {
		t.Fatal(err)
	}
	if e.media.eligibleCalls != 0 {
		t.Fatalf("orphan pass took media lock for %d known recordings, want 0", e.media.eligibleCalls)
	}

	orphan, orphanFile := e.seed(t, nil)
	if err := e.metadata.DeleteMetadata(ctx, orphan.RecordingID); err != nil {
		t.Fatal(err)
	}
	if _, err := e.service.sweep(ctx, now); err != nil {
		t.Fatal(err)
	}
	if e.media.eligibleCalls != 1 {
		t.Fatalf("orphan pass took media lock %d times, want 1", e.media.eligibleCalls)
	}
	if _, err := os.Stat(filepath.Dir(orphanFile)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("orphan directory remained: %v", err)
	}
}

func TestOrphanSweepIsolatesBadDirectoriesAndSymlinks(t *testing.T) {
	e := newTestEnv(t)
	ctx := context.Background()
	now := time.Now()

	// Seed a known recording to obtain the storage root path.
	kept, keptFile := e.seed(t, nil)
	storageRoot := filepath.Dir(filepath.Dir(keptFile))

	// Required C2 symlink test: an orphan directory with media.ts symlinked to an
	// outside file must be removed without touching the outside target file.
	outside := filepath.Join(t.TempDir(), "outside.txt")
	if err := os.WriteFile(outside, []byte("preserve me"), 0o600); err != nil {
		t.Fatal(err)
	}
	symlinkOrphanID := uuid.NewString()
	symlinkOrphanDir := filepath.Join(storageRoot, symlinkOrphanID)
	if err := os.Mkdir(symlinkOrphanDir, 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, filepath.Join(symlinkOrphanDir, "media.ts")); err != nil {
		t.Fatal(err)
	}

	// A directory with a symlink media.ts that DOES have a metadata row must be kept.
	symlinkRowID := uuid.NewString()
	symlinkRowDir := filepath.Join(storageRoot, symlinkRowID)
	if err := os.Mkdir(symlinkRowDir, 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, filepath.Join(symlinkRowDir, "media.ts")); err != nil {
		t.Fatal(err)
	}
	if _, err := e.metadata.CreateMetadata(ctx, model.Recording{
		RecordingID: symlinkRowID, SensorID: "cleanup-test", State: "ready",
		RecordingPath: "file://" + filepath.Join(symlinkRowDir, "media.ts"),
		StartTS:       now.Add(-time.Minute), CreationTS: now,
	}); err != nil {
		t.Fatal(err)
	}

	// Healthy orphan directory.
	healthyOrphan, healthyFile := e.seed(t, nil)
	if err := e.metadata.DeleteMetadata(ctx, healthyOrphan.RecordingID); err != nil {
		t.Fatal(err)
	}

	// Unreadable orphan directory must not block healthy orphans.
	var badID string
	var badDir string
	if os.Geteuid() != 0 {
		badID = uuid.NewString()
		badDir = filepath.Join(storageRoot, badID)
		if err := os.Mkdir(badDir, 0o700); err != nil {
			t.Fatal(err)
		}
		if err := os.Chmod(badDir, 0o000); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = os.Chmod(badDir, 0o700) })
	}

	_, err := e.service.sweep(ctx, now)
	if badID != "" {
		if err == nil || !strings.Contains(err.Error(), badID) {
			t.Fatalf("expected error naming unreadable dir %s, got %v", badID, err)
		}
	} else if err != nil {
		t.Fatalf("unexpected sweep error: %v", err)
	}

	if _, err := os.Stat(symlinkOrphanDir); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("symlink orphan directory remained: %v", err)
	}
	data, err := os.ReadFile(outside)
	if err != nil || string(data) != "preserve me" {
		t.Fatalf("outside target modified or removed: %q %v", data, err)
	}
	if _, err := os.Stat(symlinkRowDir); err != nil {
		t.Fatalf("known recording with symlink media.ts was deleted: %v", err)
	}
	if _, err := os.Stat(filepath.Dir(healthyFile)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("healthy orphan remained: %v", err)
	}
	if _, err := e.metadata.GetMetadataByRecordingID(ctx, kept.RecordingID); err != nil {
		t.Fatalf("kept recording deleted: %v", err)
	}

	if badID != "" {
		if err := os.Chmod(badDir, 0o700); err != nil {
			t.Fatal(err)
		}
		if _, err := e.service.sweep(ctx, now); err != nil {
			t.Fatalf("sweep after fixing permissions failed: %v", err)
		}
		if _, err := os.Stat(badDir); !errors.Is(err, os.ErrNotExist) {
			t.Fatalf("recovered orphan directory remained: %v", err)
		}
	}
}

func TestSweepSummaryBoundsErrors(t *testing.T) {
	e := newTestEnv(t)
	ctx := context.Background()
	now := time.Now()
	for range 15 {
		e.seed(t, &now)
	}
	e.media.deleteErr = errors.New("disk unavailable")

	var output bytes.Buffer
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewJSONHandler(&output, nil)))
	defer slog.SetDefault(previous)

	if _, err := e.service.sweep(ctx, now); err == nil {
		t.Fatal("expected sweep error")
	}
	type logSummary struct {
		Message string `json:"msg"`
		Failed  int    `json:"failed_operations"`
		Error   string `json:"error"`
	}
	decoder := json.NewDecoder(&output)
	var summary logSummary
	found := false
	for {
		var entry logSummary
		if err := decoder.Decode(&entry); errors.Is(err, io.EOF) {
			break
		} else if err != nil {
			t.Fatal(err)
		}
		if entry.Message == "media cleanup summary" {
			summary = entry
			found = true
		}
	}
	if !found {
		t.Fatal("missing summary log entry")
	}
	if summary.Failed != 15 {
		t.Fatalf("failed_operations = %d, want 15", summary.Failed)
	}
	if got := strings.Count(summary.Error, "disk unavailable"); got != maxSummaryErrors {
		t.Fatalf("logged error count = %d, want %d; error=%q", got, maxSummaryErrors, summary.Error)
	}
}

type emptyMetadata struct {
	storage.MetadataHandler
	calls    atomic.Int64
	before   func()
	duration time.Duration
}

func (m *emptyMetadata) ListMetadata(context.Context, model.RecordingFilter) ([]model.Recording, string, error) {
	m.calls.Add(1)
	if m.before != nil {
		m.before()
	}
	if m.duration > 0 {
		time.Sleep(m.duration)
	}
	return nil, "", nil
}

type emptyMedia struct{ MediaRemover }

func (emptyMedia) ListMedia(context.Context) (map[string]string, error) { return nil, nil }

func TestScheduleEmptyAndInvalid(t *testing.T) {
	for _, schedule := range []string{"@daily", "   "} {
		if _, err := NewService(&emptyMetadata{}, emptyMedia{}, schedule); err == nil {
			t.Fatalf("expected error for invalid schedule %q", schedule)
		}
	}

	synctest.Test(t, func(t *testing.T) {
		metadata := &emptyMetadata{}
		svc, err := NewService(metadata, emptyMedia{}, "")
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = svc.Close() }()

		synctest.Wait()
		time.Sleep(48 * time.Hour)
		synctest.Wait()
		if got := metadata.calls.Load(); got != 0 {
			t.Fatalf("empty schedule ran %d sweeps, want 0", got)
		}
	})
}

func setMinimumClock(t *testing.T, tm time.Time) {
	t.Helper()
	prev := minimumClock
	minimumClock = tm
	t.Cleanup(func() { minimumClock = prev })
}

func TestCronScheduleAndShutdown(t *testing.T) {
	setMinimumClock(t, time.Date(1999, 1, 1, 0, 0, 0, 0, time.UTC))
	synctest.Test(t, func(t *testing.T) {
		metadata := &emptyMetadata{}
		svc, err := NewService(metadata, emptyMedia{}, "0 3 * * *")
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = svc.Close() }()

		synctest.Wait()
		if got := metadata.calls.Load(); got != 0 {
			t.Fatalf("startup sweeps = %d, want 0", got)
		}

		time.Sleep(3*time.Hour - time.Nanosecond)
		synctest.Wait()
		if got := metadata.calls.Load(); got != 0 {
			t.Fatalf("cleanup ran before 03:00 UTC: %d", got)
		}

		time.Sleep(time.Nanosecond)
		synctest.Wait()
		if got := metadata.calls.Load(); got != 1 {
			t.Fatalf("first scheduled sweep = %d, want 1", got)
		}

		time.Sleep(24 * time.Hour)
		synctest.Wait()
		if got := metadata.calls.Load(); got != 2 {
			t.Fatalf("second scheduled sweep = %d, want 2", got)
		}

		_ = svc.Close()
		time.Sleep(24 * time.Hour)
		synctest.Wait()
		if got := metadata.calls.Load(); got != 2 {
			t.Fatalf("cleanup continued after shutdown: %d", got)
		}
	})
}

func TestCronOverlapSkip(t *testing.T) {
	setMinimumClock(t, time.Date(1999, 1, 1, 0, 0, 0, 0, time.UTC))
	var output bytes.Buffer
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewJSONHandler(&output, nil)))
	defer slog.SetDefault(previous)

	synctest.Test(t, func(t *testing.T) {
		metadata := &emptyMetadata{}
		metadata.before = func() {
			if metadata.calls.Load() == 1 {
				time.Sleep(90 * time.Second)
			}
		}
		svc, err := NewService(metadata, emptyMedia{}, "* * * * *")
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = svc.Close() }()

		// First run at 00:01:00Z takes 90s (until 00:02:30Z), skipping 00:02:00Z.
		time.Sleep(time.Minute)
		synctest.Wait()
		time.Sleep(90 * time.Second)
		synctest.Wait()
		if got := metadata.calls.Load(); got != 1 {
			t.Fatalf("sweeps after slow run = %d, want 1", got)
		}

		// Should not run at 00:02:59Z; next run is 00:03:00Z.
		time.Sleep(29 * time.Second)
		synctest.Wait()
		if got := metadata.calls.Load(); got != 1 {
			t.Fatalf("sweeps before 00:03:00Z = %d, want 1", got)
		}

		time.Sleep(time.Second)
		synctest.Wait()
		if got := metadata.calls.Load(); got != 2 {
			t.Fatalf("sweeps at 00:03:00Z = %d, want 2", got)
		}
	})

	if !strings.Contains(output.String(), "cleanup run overlapped scheduled time") {
		t.Fatalf("expected overlap warning log, got: %s", output.String())
	}
}

func TestCronLateStartWarning(t *testing.T) {
	setMinimumClock(t, time.Date(1999, 1, 1, 0, 0, 0, 0, time.UTC))
	var output bytes.Buffer
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewJSONHandler(&output, nil)))
	defer slog.SetDefault(previous)

	synctest.Test(t, func(t *testing.T) {
		metadata := &emptyMetadata{}
		ctx, cancel := context.WithCancel(context.Background())
		svc := &Service{
			metadata: metadata, media: emptyMedia{}, schedule: Schedule{expr: "0 * * * *"},
			cancel: cancel, done: make(chan struct{}), enabled: true,
		}
		// The host wakes at 02:30Z, after the 00:00Z run and the 01:00Z and 02:00Z runs were due.
		time.Sleep(150 * time.Minute)
		go svc.run(ctx, time.Date(2000, 1, 1, 0, 0, 0, 0, time.UTC))
		defer func() { _ = svc.Close() }()
		synctest.Wait()

		st := svc.Status()
		wantNext := time.Date(2000, 1, 1, 3, 0, 0, 0, time.UTC)
		if got := metadata.calls.Load(); got != 1 || st.NextRun == nil || !st.NextRun.Equal(wantNext) {
			t.Fatalf("sweeps = %d, next_run = %v; want 1 and %v", got, st.NextRun, wantNext)
		}
	})

	logs := output.String()
	if !strings.Contains(logs, "cleanup run started late") || strings.Contains(logs, "overlapped") {
		t.Fatalf("expected only late-start warning log, got: %s", logs)
	}
}

func TestClockGuardSkipsRun(t *testing.T) {
	setMinimumClock(t, time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC))
	var output bytes.Buffer
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewJSONHandler(&output, nil)))
	defer slog.SetDefault(previous)

	synctest.Test(t, func(t *testing.T) {
		dir := filepath.Join(t.TempDir(), "storage")
		metadata, err := storage.OpenMetadataStore(dir)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = metadata.Close() }()
		media, err := storage.OpenMediaStore(dir, 0)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = media.Close() }()

		ctx := context.Background()
		id := uuid.NewString()
		filename, uri, err := media.PrepareMedia(ctx, id)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filename, []byte("source"), 0o600); err != nil {
			t.Fatal(err)
		}
		if _, _, err := media.PutMedia(ctx, uri); err != nil {
			t.Fatal(err)
		}
		past := time.Date(1999, 12, 31, 0, 0, 0, 0, time.UTC)
		if _, err := metadata.CreateMetadata(ctx, model.Recording{
			RecordingID: id, SensorID: "cleanup-test", State: "ready", RecordingPath: uri,
			StartTS: past.Add(-time.Minute), EndTS: &past, CreationTS: past, ExpiryTS: &past,
		}); err != nil {
			t.Fatal(err)
		}

		svc, err := NewService(metadata, media, "* * * * *")
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = svc.Close() }()

		time.Sleep(time.Minute)
		synctest.Wait()

		if _, err := metadata.GetMetadataByRecordingID(ctx, id); err != nil {
			t.Fatalf("clock-guarded run deleted metadata: %v", err)
		}
		if _, err := os.Stat(filename); err != nil {
			t.Fatalf("clock-guarded run deleted media: %v", err)
		}
	})

	if !strings.Contains(output.String(), "skipping cleanup run: system clock is earlier than minimum date") {
		t.Fatalf("expected clock guard warning log, got: %s", output.String())
	}
}

func TestServiceStatus(t *testing.T) {
	// Disabled schedule: enabled=false and all timestamps/counts are nil.
	synctest.Test(t, func(t *testing.T) {
		disabled, err := NewService(&emptyMetadata{}, emptyMedia{}, "")
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = disabled.Close() }()
		st := disabled.Status()
		if st.Enabled || st.NextRun != nil || st.LastRun != nil || st.LastBytesFreed != nil {
			t.Fatalf("unexpected disabled status: %+v", st)
		}
	})

	// Clock-guard skip advances next_run without changing last_run or last_bytes_freed.
	setMinimumClock(t, time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC))
	synctest.Test(t, func(t *testing.T) {
		svc, err := NewService(&emptyMetadata{}, emptyMedia{}, "0 3 * * *")
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = svc.Close() }()

		initial := svc.Status()
		wantFirstNext := time.Date(2000, 1, 1, 3, 0, 0, 0, time.UTC)
		if !initial.Enabled || initial.NextRun == nil || !initial.NextRun.Equal(wantFirstNext) ||
			initial.LastRun != nil || initial.LastBytesFreed != nil {
			t.Fatalf("unexpected initial status: %+v", initial)
		}

		time.Sleep(3 * time.Hour)
		synctest.Wait()
		skipped := svc.Status()
		wantSecondNext := time.Date(2000, 1, 2, 3, 0, 0, 0, time.UTC)
		if !skipped.Enabled || skipped.NextRun == nil || !skipped.NextRun.Equal(wantSecondNext) ||
			skipped.LastRun != nil || skipped.LastBytesFreed != nil {
			t.Fatalf("clock-guard skip altered last_run/last_bytes_freed: %+v", skipped)
		}
	})

	// Enabled schedule after a real run reports last_run, last_bytes_freed, and next_run.
	synctest.Test(t, func(t *testing.T) {
		// Advance past minimumClock (2026-01-01 UTC) before starting the service.
		time.Sleep(time.Until(time.Date(2026, 6, 1, 0, 0, 0, 0, time.UTC)))

		dir := filepath.Join(t.TempDir(), "storage")
		metadata, err := storage.OpenMetadataStore(dir)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = metadata.Close() }()
		media, err := storage.OpenMediaStore(dir, 0)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = media.Close() }()

		ctx := context.Background()
		seedMedia := func(expiry *time.Time) (model.Recording, string) {
			id := uuid.NewString()
			fn, uri, err := media.PrepareMedia(ctx, id)
			if err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(fn, []byte("source"), 0o600); err != nil {
				t.Fatal(err)
			}
			if _, _, err := media.PutMedia(ctx, uri); err != nil {
				t.Fatal(err)
			}
			end := time.Now().UTC()
			rec, err := metadata.CreateMetadata(ctx, model.Recording{
				RecordingID: id, SensorID: "status-test", State: "ready", RecordingPath: uri,
				StartTS: end.Add(-time.Minute), EndTS: &end, CreationTS: end, ExpiryTS: expiry,
			})
			if err != nil {
				t.Fatal(err)
			}
			return rec, fn
		}
		past := time.Date(2026, 5, 31, 0, 0, 0, 0, time.UTC)
		expRec, _ := seedMedia(&past)
		if _, _, err := media.PutDerived(ctx, expRec.RecordingPath, "frame-0.png", func(p string) error {
			return os.WriteFile(p, []byte("derived"), 0o600)
		}); err != nil {
			t.Fatal(err)
		}
		orphan, _ := seedMedia(nil)
		if err := metadata.DeleteMetadata(ctx, orphan.RecordingID); err != nil {
			t.Fatal(err)
		}
		busyRec, _ := seedMedia(&past)
		release, err := media.AcquireMedia(ctx, busyRec.RecordingPath)
		if err != nil {
			t.Fatal(err)
		}
		defer release()

		svc, err := NewService(metadata, media, "0 3 * * *")
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = svc.Close() }()

		wantRun := time.Date(2026, 6, 1, 3, 0, 0, 0, time.UTC)
		beforeRun := svc.Status()
		if !beforeRun.Enabled || beforeRun.NextRun == nil || !beforeRun.NextRun.Equal(wantRun) ||
			beforeRun.LastRun != nil || beforeRun.LastBytesFreed != nil {
			t.Fatalf("unexpected initial enabled status: %+v", beforeRun)
		}

		time.Sleep(3 * time.Hour)
		synctest.Wait()

		wantFreed := int64(2*len("source") + len("derived"))
		wantNext := time.Date(2026, 6, 2, 3, 0, 0, 0, time.UTC)
		afterRun := svc.Status()
		if !afterRun.Enabled || afterRun.LastRun == nil || !afterRun.LastRun.Equal(wantRun) ||
			afterRun.LastBytesFreed == nil || *afterRun.LastBytesFreed != wantFreed ||
			afterRun.NextRun == nil || !afterRun.NextRun.Equal(wantNext) {
			t.Fatalf("unexpected status after run: %+v (want freed=%d)", afterRun, wantFreed)
		}
	})
}

func TestSchedulerStopsWhenNextRunIsUnreachable(t *testing.T) {
	cases := []struct {
		name         string
		minimumClock time.Time
		wantSweeps   int64
	}{
		{name: "after sweep", minimumClock: time.Date(1999, 1, 1, 0, 0, 0, 0, time.UTC), wantSweeps: 1},
		{name: "after clock guard skip", minimumClock: time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			setMinimumClock(t, tc.minimumClock)
			synctest.Test(t, func(t *testing.T) {
				metadata := &emptyMetadata{}
				ctx, cancel := context.WithCancel(context.Background())
				next := time.Now().Add(time.Minute)
				svc := &Service{
					metadata: metadata, media: emptyMedia{}, schedule: Schedule{expr: "0 0 30 2 *"},
					cancel: cancel, done: make(chan struct{}), enabled: true, nextRun: &next,
				}
				go svc.run(ctx, next)
				defer func() { _ = svc.Close() }()

				time.Sleep(time.Minute)
				synctest.Wait()
				select {
				case <-svc.done:
				default:
					t.Fatal("scheduler kept running without a next run time")
				}
				if got := metadata.calls.Load(); got != tc.wantSweeps {
					t.Fatalf("sweeps = %d, want %d", got, tc.wantSweeps)
				}
				st := svc.Status()
				if st.NextRun != nil || (st.LastRun != nil) != (tc.wantSweeps > 0) {
					t.Fatalf("unexpected status after stop: %+v", st)
				}
			})
		})
	}
}

type partialListMedia struct{ emptyMedia }

func (partialListMedia) ListMedia(context.Context) (map[string]string, error) {
	return nil, errors.Join(errors.New("bad dir a"), errors.New("bad dir b"))
}

func TestListMediaErrorCountsAsOneFailure(t *testing.T) {
	var output bytes.Buffer
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewJSONHandler(&output, nil)))
	defer slog.SetDefault(previous)

	svc := &Service{metadata: &emptyMetadata{}, media: partialListMedia{}}
	if _, err := svc.sweep(context.Background(), time.Now()); err == nil ||
		!strings.Contains(err.Error(), "bad dir a") || !strings.Contains(err.Error(), "bad dir b") {
		t.Fatalf("sweep error = %v, want both listing errors", err)
	}
	var summary struct {
		Failed int `json:"failed_operations"`
	}
	if err := json.Unmarshal(output.Bytes(), &summary); err != nil {
		t.Fatal(err)
	}
	if summary.Failed != 1 {
		t.Fatalf("failed_operations = %d, want 1", summary.Failed)
	}
}
