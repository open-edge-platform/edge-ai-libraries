// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

package storage

import (
	"context"
	"encoding/base64"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/model"
)

func testStores(t *testing.T) (*MetadataStore, *MediaStore, string) {
	t.Helper()
	dir := filepath.Join(t.TempDir(), "records")
	metadata, err := OpenMetadataStore(dir)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := metadata.Close(); err != nil {
			t.Error(err)
		}
	})
	media, err := OpenMediaStore(dir, 0)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := media.Close(); err != nil {
			t.Error(err)
		}
	})
	return metadata, media, dir
}

func testRecording(t *testing.T, media *MediaStore) model.Recording {
	t.Helper()
	recordingUUID := uuid.New()
	recordingID := base64.RawURLEncoding.EncodeToString(recordingUUID[:])
	_, uri, err := media.PrepareMedia(context.Background(), recordingID)
	if err != nil {
		t.Fatal(err)
	}
	return model.Recording{
		RecordingID: recordingID, SensorID: "camera", RecordingPath: uri,
		StartTS:    time.Date(2026, 1, 1, 0, 0, 0, 123456789, time.UTC),
		CreationTS: time.Date(2026, 1, 1, 0, 1, 0, 987654321, time.UTC),
		State:      "recording", Metadata: map[string]any{"label": "door", "a.b": "literal"},
	}
}

func TestSchemaSerializationAndReopen(t *testing.T) {
	metadata, media, dir := testStores(t)
	ctx := context.Background()
	rec := testRecording(t, media)
	created, err := metadata.CreateMetadata(ctx, rec)
	if err != nil {
		t.Fatal(err)
	}
	got, err := metadata.GetMetadataByRecordingID(ctx, created.RecordingID)
	if err != nil || !got.StartTS.Equal(rec.StartTS) || !got.CreationTS.Equal(rec.CreationTS) ||
		got.EndTS != nil || got.Codec != nil || got.SizeBytes != nil || got.ErrorDetail != nil {
		t.Fatalf("nanosecond/NULL round trip: %+v %v", got, err)
	}
	var stored int64
	if err := metadata.db.Raw("SELECT start_ts FROM recordings WHERE recording_id = ?", rec.RecordingID).Scan(&stored).Error; err != nil ||
		stored != rec.StartTS.UnixNano() {
		t.Fatalf("timestamp is not INTEGER nanoseconds: %d %v", stored, err)
	}
	var storedID string
	if err := metadata.db.Raw("SELECT recording_id FROM recordings WHERE recording_id = ?", rec.RecordingID).
		Scan(&storedID).Error; err != nil || storedID != rec.RecordingID || len(storedID) != 22 {
		t.Fatalf("database recording ID = %q: %v", storedID, err)
	}
	var indexes []struct{ Name string }
	if err := metadata.db.Raw("PRAGMA index_list('recordings')").Scan(&indexes).Error; err != nil {
		t.Fatal(err)
	}
	found := map[string]bool{}
	for _, index := range indexes {
		found[index.Name] = true
	}
	if !found["idx_recordings_sensor_stream"] {
		t.Fatal("sensor/stream index is missing")
	}
	if found["idx_recordings_expiry"] {
		t.Fatal("expiry index still exists")
	}
	if _, err := OpenMetadataStore(dir); err == nil {
		t.Fatal("second instance acquired the same metadata storage")
	}
	if err := metadata.Close(); err != nil {
		t.Fatal(err)
	}
	reopened, err := OpenMetadataStore(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := reopened.Close(); err != nil {
			t.Error(err)
		}
	}()
	got, err = reopened.GetMetadataByRecordingID(ctx, rec.RecordingID)
	if err != nil || !got.StartTS.Equal(rec.StartTS) {
		t.Fatalf("migration was not idempotent: %+v %v", got, err)
	}
}

func TestListMedia(t *testing.T) {
	_, media, dir := testStores(t)
	rec := testRecording(t, media)
	if err := os.WriteFile(filepath.Join(dir, rec.RecordingID, "media.ts"), []byte("source"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(filepath.Join(dir, "unrelated"), 0o700); err != nil {
		t.Fatal(err)
	}
	orphanID := uuid.NewString()
	if err := os.Mkdir(filepath.Join(dir, orphanID), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(t.TempDir(), filepath.Join(dir, uuid.NewString())); err != nil {
		t.Fatal(err)
	}
	listed, err := media.ListMedia(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if len(listed) != 2 || listed[rec.RecordingID] != rec.RecordingPath {
		t.Fatalf("listed media = %v, want source and empty orphan directory", listed)
	}
	if _, ok := listed[orphanID]; !ok {
		t.Fatalf("empty orphan directory %s was not listed", orphanID)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := media.ListMedia(ctx); !errors.Is(err, context.Canceled) {
		t.Fatalf("canceled listing: %v", err)
	}
}

func TestDeleteMediaIfEligibleRemovesDerived(t *testing.T) {
	ctx := context.Background()
	_, media, dir := testStores(t)
	rec := testRecording(t, media)
	source := filepath.Join(dir, rec.RecordingID, "media.ts")
	if err := os.WriteFile(source, []byte("source"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := media.PutDerived(ctx, rec.RecordingPath, "frame-0.jpeg", func(path string) error {
		return os.WriteFile(path, []byte("derived"), 0o600)
	}); err != nil {
		t.Fatal(err)
	}

	if _, _, err := media.PutMedia(ctx, rec.RecordingPath); err != nil {
		t.Fatal(err)
	}
	if _, deleted, err := media.DeleteMediaIfEligibleFreed(ctx, rec.RecordingPath, func() (bool, error) {
		return false, nil
	}); err != nil || deleted {
		t.Fatalf("ineligible deletion: deleted=%v error=%v", deleted, err)
	}
	if _, err := os.Stat(source); err != nil {
		t.Fatalf("ineligible source removed: %v", err)
	}
	file, err := media.OpenDerived(ctx, rec.RecordingPath, "frame-0.jpeg")
	if err != nil {
		t.Fatalf("ineligible derived media removed: %v", err)
	}
	_ = file.Close()
	if _, deleted, err := media.DeleteMediaIfEligibleFreed(ctx, rec.RecordingPath, alwaysEligible); err != nil || !deleted {
		t.Fatalf("eligible deletion: deleted=%v error=%v", deleted, err)
	}
	if _, err := os.Stat(filepath.Dir(source)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("recording directory remains: %v", err)
	}
	if _, err := media.OpenDerived(ctx, rec.RecordingPath, "frame-0.jpeg"); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("derived media remains: %v", err)
	}
	if media.UsedBytes() != 0 {
		t.Fatalf("used bytes = %d, want zero", media.UsedBytes())
	}
	if _, deleted, err := media.DeleteMediaIfEligibleFreed(ctx, rec.RecordingPath, alwaysEligible); err != nil || !deleted {
		t.Fatalf("repeated deletion: deleted=%v error=%v", deleted, err)
	}
}

func TestListMediaIncludesDerivedOnlyDirectories(t *testing.T) {
	ctx := context.Background()
	_, media, dir := testStores(t)
	rec := testRecording(t, media)
	if _, _, err := media.PutDerived(ctx, rec.RecordingPath, "frame-0.jpeg", func(path string) error {
		return os.WriteFile(path, []byte("derived"), 0o600)
	}); err != nil {
		t.Fatal(err)
	}
	if err := os.Remove(filepath.Join(dir, rec.RecordingID, "media.ts")); err != nil && !errors.Is(err, os.ErrNotExist) {
		t.Fatal(err)
	}
	listed, err := media.ListMedia(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if listed[rec.RecordingID] != rec.RecordingPath {
		t.Fatal("derived-only directory was not listed for orphan cleanup")
	}
	if err := media.DeleteMedia(ctx, rec.RecordingPath); err != nil {
		t.Fatal(err)
	}
	if media.UsedBytes() != 0 {
		t.Fatalf("orphan media is still charged: %d", media.UsedBytes())
	}
}

func TestLegacyRecordingIDRemainsAccessible(t *testing.T) {
	metadata, media, _ := testStores(t)
	ctx := context.Background()
	current := testRecording(t, media)
	legacyID := uuid.NewString()
	_, legacyURI, err := media.PrepareMedia(ctx, legacyID)
	if err != nil {
		t.Fatal(err)
	}
	legacy := current
	legacy.RecordingID, legacy.RecordingPath = legacyID, legacyURI
	for _, rec := range []model.Recording{current, legacy} {
		if _, err := metadata.CreateMetadata(ctx, rec); err != nil {
			t.Fatal(err)
		}
	}
	seen := make(map[string]bool)
	cursor := ""
	for range 2 {
		page, next, err := metadata.ListMetadata(ctx, model.RecordingFilter{Limit: 1, Cursor: cursor})
		if err != nil || len(page) != 1 || seen[page[0].RecordingID] {
			t.Fatalf("mixed-ID pagination: %+v %q %v", page, next, err)
		}
		seen[page[0].RecordingID] = true
		cursor = next
	}
	if len(seen) != 2 || !seen[current.RecordingID] || !seen[legacyID] || cursor != "" {
		t.Fatalf("mixed-ID pagination missed records: %+v %q", seen, cursor)
	}
	if _, err := media.OpenMedia(ctx, legacyURI); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("legacy URI rejected before file lookup: %v", err)
	}
	if err := media.DeleteMedia(ctx, legacyURI); err != nil {
		t.Fatalf("legacy media not deletable: %v", err)
	}
}

func TestBatchRollbackFiltersAndPagination(t *testing.T) {
	metadata, media, _ := testStores(t)
	ctx := context.Background()
	first, second := testRecording(t, media), testRecording(t, media)
	second.SensorID = "other-camera"
	second.StartTS = first.StartTS.Add(time.Second)
	end := second.StartTS.Add(time.Second)
	second.EndTS = &end
	if _, err := metadata.createBatch(ctx, []model.Recording{first, second}); err != nil {
		t.Fatal(err)
	}
	bad := testRecording(t, media)
	bad.State = "unsupported"
	valid := testRecording(t, media)
	if _, err := metadata.createBatch(ctx, []model.Recording{valid, bad}); err == nil {
		t.Fatal("CHECK constraint was not enforced")
	}
	if _, err := metadata.GetMetadataByRecordingID(ctx, valid.RecordingID); !errors.Is(err, ErrNotFound) {
		t.Fatalf("failed batch partially committed: %v", err)
	}
	page, cursor, err := metadata.ListMetadata(ctx, model.RecordingFilter{Limit: 1})
	if err != nil || len(page) != 1 || cursor == "" {
		t.Fatalf("first page: %+v %q %v", page, cursor, err)
	}
	next, last, err := metadata.ListMetadata(ctx, model.RecordingFilter{Limit: 1, Cursor: cursor})
	if err != nil || len(next) != 1 || next[0].RecordingID == page[0].RecordingID || last != "" {
		t.Fatalf("second page: %+v %q %v", next, last, err)
	}
	for _, filter := range []model.RecordingFilter{
		{SensorID: "camera", Metadata: map[string]any{"a.b": "literal"}},
	} {
		got, _, err := metadata.ListMetadata(ctx, filter)
		if err != nil || len(got) != 1 || got[0].RecordingID != first.RecordingID {
			t.Fatalf("AND filter: %+v %v", got, err)
		}
	}
	for _, test := range []struct {
		name   string
		filter model.RecordingFilter
		want   string
	}{
		{"inclusive start bound", model.RecordingFilter{StartTS: second.StartTS}, second.RecordingID},
		{"inclusive end bound", model.RecordingFilter{EndTS: end}, second.RecordingID},
		{"inclusive contained window", model.RecordingFilter{StartTS: second.StartTS, EndTS: end}, second.RecordingID},
	} {
		t.Run(test.name, func(t *testing.T) {
			got, _, err := metadata.ListMetadata(ctx, test.filter)
			if err != nil || len(got) != 1 || got[0].RecordingID != test.want {
				t.Fatalf("time filter %+v: got %+v, want %q; err=%v", test.filter, got, test.want, err)
			}
		})
	}
	openMatches, _, err := metadata.ListMetadata(ctx, model.RecordingFilter{StartTS: first.StartTS})
	if err != nil || len(openMatches) != 2 {
		t.Fatalf("start-only filter should include open recordings: got %+v; err=%v", openMatches, err)
	}
	closedMatches, _, err := metadata.ListMetadata(ctx, model.RecordingFilter{EndTS: end})
	if err != nil || len(closedMatches) != 1 || closedMatches[0].RecordingID != second.RecordingID {
		t.Fatalf("end filter should exclude open recordings: got %+v; err=%v", closedMatches, err)
	}
	got, _, err := metadata.ListMetadata(ctx, model.RecordingFilter{Metadata: map[string]any{"label' OR 1=1 --": "door"}})
	if err != nil || len(got) != 0 {
		t.Fatalf("metadata key escaped its bound parameter: %+v %v", got, err)
	}
	if _, _, err := metadata.ListMetadata(ctx, model.RecordingFilter{Cursor: "malformed"}); !errors.Is(err, ErrInvalidFilter) {
		t.Fatalf("invalid cursor: %v", err)
	}
}

// TestMediaDurabilityDeletionAndRecovery exercises the same storage mechanics
// the old combined store's RecoverInterrupted relied on; recovery itself is
// now record.Service's responsibility and is covered in that package.
func TestMediaDurabilityDeletionAndRecovery(t *testing.T) {
	metadata, media, dir := testStores(t)
	ctx := context.Background()
	rec := testRecording(t, media)
	filename, err := media.relativeMedia(rec.RecordingPath)
	if err != nil {
		t.Fatal(err)
	}
	if err := media.root.WriteFile(filename, []byte("unfinished media"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := media.PutMedia(ctx, rec.RecordingPath); err != nil {
		t.Fatal(err)
	}
	if _, err := metadata.CreateMetadata(ctx, rec); err != nil {
		t.Fatal(err)
	}
	// Simulate what record.Service's restart recovery does: mark the
	// interrupted recording failed, then delete its media.
	rec.State, rec.ErrorDetail = "failed", ptr("recording interrupted by service restart")
	if _, err := metadata.UpdateMetadata(ctx, rec.RecordingID, rec); err != nil {
		t.Fatal(err)
	}
	if err := media.DeleteMedia(ctx, rec.RecordingPath); err != nil {
		t.Fatal(err)
	}
	failed, err := metadata.GetMetadataByRecordingID(ctx, rec.RecordingID)
	if err != nil || failed.State != "failed" || failed.ErrorDetail == nil {
		t.Fatalf("restart claimed successful recording: %+v %v", failed, err)
	}
	if _, err := media.OpenMedia(ctx, rec.RecordingPath); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("interrupted media remains: %v", err)
	}
	if err := media.DeleteMedia(ctx, rec.RecordingPath); err != nil {
		t.Fatalf("retry cleanup is not idempotent: %v", err)
	}
	if err := metadata.DeleteMetadata(ctx, rec.RecordingID); err != nil {
		t.Fatal(err)
	}
	if err := metadata.DeleteMetadata(ctx, rec.RecordingID); !errors.Is(err, ErrNotFound) {
		t.Fatalf("duplicate deletion: %v", err)
	}
	for _, uri := range []string{"file:///etc/passwd", "file://host/remote", "file://" + filepath.Join(dir, databaseName)} {
		if _, err := media.OpenMedia(ctx, uri); err == nil {
			t.Fatalf("unsafe URI accepted: %s", uri)
		}
	}
}

func TestDeleteExpiredMetadata(t *testing.T) {
	metadata, media, _ := testStores(t)
	ctx := context.Background()
	now := time.Now().UTC()
	past := now.Add(-time.Minute)
	future := now.Add(time.Minute)

	seedRow := func(state string, expiry *time.Time) model.Recording {
		rec := testRecording(t, media)
		rec.State = state
		rec.ExpiryTS = expiry
		created, err := metadata.CreateMetadata(ctx, rec)
		if err != nil {
			t.Fatal(err)
		}
		return created
	}

	active := seedRow("recording", &past)
	finalizing := seedRow("finalizing", &past)
	noExpiry := seedRow("ready", nil)
	unexpired := seedRow("ready", &future)
	expiredReady := seedRow("ready", &past)
	expiredExact := seedRow("failed", &now)

	for _, id := range []string{active.RecordingID, finalizing.RecordingID, noExpiry.RecordingID, unexpired.RecordingID, uuid.NewString()} {
		deleted, err := metadata.DeleteExpiredMetadata(ctx, id, now)
		if err != nil || deleted {
			t.Fatalf("DeleteExpiredMetadata(%s) = (%v, %v), want (false, nil)", id, deleted, err)
		}
	}
	if deleted, err := metadata.DeleteExpiredMetadata(ctx, expiredReady.RecordingID, time.Time{}); err != nil || deleted {
		t.Fatalf("zero now: (%v, %v), want (false, nil)", deleted, err)
	}
	for _, rec := range []model.Recording{expiredReady, expiredExact} {
		deleted, err := metadata.DeleteExpiredMetadata(ctx, rec.RecordingID, now)
		if err != nil || !deleted {
			t.Fatalf("DeleteExpiredMetadata(%s) = (%v, %v), want (true, nil)", rec.RecordingID, deleted, err)
		}
		if _, err := metadata.GetMetadataByRecordingID(ctx, rec.RecordingID); !errors.Is(err, ErrNotFound) {
			t.Fatalf("deleted row %s still present: %v", rec.RecordingID, err)
		}
	}
	for _, id := range []string{active.RecordingID, finalizing.RecordingID, noExpiry.RecordingID, unexpired.RecordingID} {
		if _, err := metadata.GetMetadataByRecordingID(ctx, id); err != nil {
			t.Fatalf("ineligible row %s was deleted: %v", id, err)
		}
	}
}

func ptr[T any](v T) *T { return &v }
