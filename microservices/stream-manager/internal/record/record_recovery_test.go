// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

package record

import (
	"bytes"
	"context"
	"encoding/base64"
	"errors"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"

	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/model"
	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/storage"
)

func seed(t *testing.T, metadata *storage.MetadataStore, media *storage.MediaStore, state string) (model.Recording, string) {
	t.Helper()
	ctx := context.Background()
	recordingUUID := uuid.New()
	recordingID := base64.RawURLEncoding.EncodeToString(recordingUUID[:])
	filename, uri, err := media.PrepareMedia(ctx, recordingID)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filename, []byte("x"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := media.PutMedia(ctx, uri); err != nil {
		t.Fatal(err)
	}
	rec, err := metadata.CreateMetadata(ctx, model.Recording{
		RecordingID: recordingID, SensorID: "s", StartTS: time.Unix(1, 0), RecordingPath: uri,
		State: state, Metadata: map[string]any{}, CreationTS: time.Now(),
	})
	if err != nil {
		t.Fatal(err)
	}
	return rec, filename
}

func TestRecoverInterrupted(t *testing.T) {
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
	type seeded struct {
		rec      model.Recording
		filename string
		want     string
	}
	var all []seeded
	for range 150 {
		rec, filename := seed(t, metadata, media, "recording")
		all = append(all, seeded{rec, filename, "failed"})
	}
	for range 3 {
		rec, filename := seed(t, metadata, media, "finalizing")
		all = append(all, seeded{rec, filename, "failed"})
	}
	rec, filename := seed(t, metadata, media, "ready")
	all = append(all, seeded{rec, filename, "ready"})

	newTestService(t, metadata, media, 0)
	for _, s := range all {
		got, err := metadata.GetMetadataByRecordingID(context.Background(), s.rec.RecordingID)
		if err != nil {
			t.Fatal(err)
		}
		if got.State != s.want {
			t.Fatalf("state = %s, want %s", got.State, s.want)
		}
		_, statErr := os.Stat(s.filename)
		if s.want == "failed" {
			if got.ErrorDetail == nil || *got.ErrorDetail != "recording interrupted by service restart" {
				t.Fatalf("detail = %v", got.ErrorDetail)
			}
			if !errors.Is(statErr, os.ErrNotExist) {
				t.Fatalf("media kept: %v", statErr)
			}
		} else if statErr != nil {
			t.Fatalf("ready media removed: %v", statErr)
		}
	}
}

type failingMedia struct{ *storage.MediaStore }

func (failingMedia) DeleteMedia(context.Context, string) error {
	return errors.New("disk gone")
}

type failingMetadata struct{ *storage.MetadataStore }

func (failingMetadata) DeleteMetadata(context.Context, string) error { return errors.New("db gone") }

func TestDeleteOrder(t *testing.T) {
	ctx := context.Background()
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

	rec, filename := seed(t, metadata, media, "ready")
	svc := &Service{metadata: metadata, media: failingMedia{media}}
	if err := svc.DeleteRecording(ctx, rec.RecordingID); err != nil {
		t.Fatalf("media failure: %v", err)
	}
	if _, err := metadata.GetMetadataByRecordingID(ctx, rec.RecordingID); !errors.Is(err, storage.ErrNotFound) {
		t.Fatalf("row kept after media failure: %v", err)
	}
	if _, err := os.Stat(filename); err != nil {
		t.Fatalf("failed media deletion removed media: %v", err)
	}
	svc.media = media
	if err := media.DeleteMedia(ctx, rec.RecordingPath); err != nil {
		t.Fatalf("manual retry after media failure: %v", err)
	}
	rec, filename = seed(t, metadata, media, "ready")
	release, err := media.AcquireMedia(ctx, rec.RecordingPath)
	if err != nil {
		t.Fatal(err)
	}
	if err := svc.DeleteRecording(ctx, rec.RecordingID); err != nil {
		t.Fatalf("busy media: %v", err)
	}
	if _, err := metadata.GetMetadataByRecordingID(ctx, rec.RecordingID); !errors.Is(err, storage.ErrNotFound) {
		t.Fatalf("busy media metadata kept: %v", err)
	}
	if _, err := os.Stat(filename); err != nil {
		t.Fatalf("busy media removed: %v", err)
	}
	release()
	if err := media.DeleteMedia(ctx, rec.RecordingPath); err != nil {
		t.Fatalf("manual retry after media was busy: %v", err)
	}
	if _, err := os.Stat(filepath.Dir(filename)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("media kept after manual retry: %v", err)
	}

	rec, filename = seed(t, metadata, media, "ready")
	svc.metadata = failingMetadata{metadata}
	if err := svc.DeleteRecording(ctx, rec.RecordingID); !errors.Is(err, ErrCleanup) {
		t.Fatalf("metadata failure: %v", err)
	}
	if _, err := os.Stat(filename); err != nil {
		t.Fatalf("media removed before metadata: %v", err)
	}
	if _, err := metadata.GetMetadataByRecordingID(ctx, rec.RecordingID); err != nil {
		t.Fatalf("metadata must remain for retry: %v", err)
	}
	svc.metadata = metadata
	if err := svc.DeleteRecording(ctx, rec.RecordingID); err != nil {
		t.Fatalf("retry after metadata failure: %v", err)
	}
	if _, err := metadata.GetMetadataByRecordingID(ctx, rec.RecordingID); !errors.Is(err, storage.ErrNotFound) {
		t.Fatalf("row kept: %v", err)
	}

	rec, filename = seed(t, metadata, media, "failed")
	if err := svc.DeleteRecording(ctx, rec.RecordingID); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Dir(filename)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("media kept: %v", err)
	}

	rec, filename = seed(t, metadata, media, "ready")
	if err := metadata.DeleteMetadata(ctx, rec.RecordingID); err != nil {
		t.Fatal(err)
	}
	if err := svc.DeleteRecording(ctx, rec.RecordingID); !errors.Is(err, storage.ErrNotFound) {
		t.Fatalf("missing metadata should report not found: %v", err)
	}
	if _, err := os.Stat(filename); err != nil {
		t.Fatalf("media without metadata should remain for cleanup: %v", err)
	}
}

func TestRecoverInterruptedMediaDeleteFailure(t *testing.T) {
	ctx := context.Background()
	metadata, media := openStores(t)
	rec1, file1 := seed(t, metadata, media, "recording")
	rec2, file2 := seed(t, metadata, media, "finalizing")

	var output bytes.Buffer
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewJSONHandler(&output, nil)))
	defer slog.SetDefault(previous)

	svc, err := NewService(nil, metadata, failingMedia{media}, 1, 0)
	if err != nil {
		t.Fatalf("NewService failed on media delete error during recovery: %v", err)
	}
	if err := svc.Close(); err != nil {
		t.Fatal(err)
	}

	logs := output.String()
	for _, item := range []struct {
		id   string
		file string
	}{
		{rec1.RecordingID, file1},
		{rec2.RecordingID, file2},
	} {
		got, err := metadata.GetMetadataByRecordingID(ctx, item.id)
		if err != nil {
			t.Fatal(err)
		}
		if got.State != "failed" || got.ExpiryTS == nil || time.Until(*got.ExpiryTS) < FailedRecordingRetention-time.Minute {
			t.Fatalf("recording %s not marked failed with 7-day expiry: state=%s expiry=%v", item.id, got.State, got.ExpiryTS)
		}
		if _, err := os.Stat(item.file); err != nil {
			t.Fatalf("leftover media %s missing: %v", item.file, err)
		}
		if !strings.Contains(logs, item.id) {
			t.Fatalf("recovery error log missing recording_id %s: %s", item.id, logs)
		}
	}
}
