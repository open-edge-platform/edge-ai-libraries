// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

package storage

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/google/uuid"
)

func alwaysEligible() (bool, error) { return true, nil }

func TestDeleteMediaEligibility(t *testing.T) {
	_, media, _ := testStores(t)
	ctx := context.Background()
	filename, uri, release, err := media.PrepareMediaWithLease(ctx, uuid.NewString())
	if err != nil {
		t.Fatal(err)
	}
	defer release()
	called := false
	eligible := func() (bool, error) {
		called = true
		if media.mu.TryLock() {
			media.mu.Unlock()
			t.Error("eligibility check did not hold the lease mutex")
		}
		return true, nil
	}
	if _, deleted, err := media.DeleteMediaIfEligibleFreed(ctx, uri, eligible); deleted || !errors.Is(err, ErrMediaBusy) || called {
		t.Fatalf("active recording eligibility: deleted=%v error=%v checked=%v", deleted, err, called)
	}
	release()
	if _, deleted, err := media.DeleteMediaIfEligibleFreed(ctx, uri, nil); deleted || err == nil {
		t.Fatalf("missing eligibility check: deleted=%v error=%v", deleted, err)
	}
	lookupErr := errors.New("metadata unavailable")
	for _, tc := range []struct {
		name    string
		allowed bool
		err     error
	}{
		{name: "unexpired"},
		{name: "lookup failure", err: lookupErr},
		{name: "eligible", allowed: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			_, deleted, err := media.DeleteMediaIfEligibleFreed(ctx, uri, func() (bool, error) {
				_, _ = eligible()
				return tc.allowed, tc.err
			})
			if deleted != tc.allowed || !errors.Is(err, tc.err) {
				t.Fatalf("deleted=%v error=%v", deleted, err)
			}
			_, statErr := os.Stat(filepath.Dir(filename))
			if tc.allowed {
				if !errors.Is(statErr, os.ErrNotExist) {
					t.Fatalf("eligible directory remained: %v", statErr)
				}
			} else if statErr != nil {
				t.Fatalf("ineligible directory removed: %v", statErr)
			}
		})
	}
	if !called {
		t.Fatal("eligibility was not checked")
	}
}

func TestDeleteMediaByID(t *testing.T) {
	_, media, _ := testStores(t)
	ctx := context.Background()
	rec := testRecording(t, media)
	_, _, err := media.PutDerived(ctx, rec.RecordingPath, "frame-0.png", func(path string) error {
		return os.WriteFile(path, []byte("derived"), 0o600)
	})
	if err != nil {
		t.Fatal(err)
	}
	for _, id := range []string{"", ".", "..", "../" + rec.RecordingID, rec.RecordingID + "/derived", uuid.NewString()} {
		if _, err := media.deleteMediaByID(ctx, id); !errors.Is(err, os.ErrNotExist) {
			t.Fatalf("invalid or missing ID %q: %v", id, err)
		}
	}
	cancelled, cancel := context.WithCancel(ctx)
	cancel()
	if _, err := media.deleteMediaByID(cancelled, rec.RecordingID); !errors.Is(err, context.Canceled) {
		t.Fatalf("cancelled deletion: %v", err)
	}
	release, err := media.AcquireMedia(ctx, rec.RecordingPath)
	if err != nil {
		t.Fatal(err)
	}
	defer release()
	if _, err := media.deleteMediaByID(ctx, rec.RecordingID); !errors.Is(err, ErrMediaBusy) {
		t.Fatalf("leased directory was not protected: %v", err)
	}
	release()
	if _, err := media.deleteMediaByID(ctx, rec.RecordingID); err != nil {
		t.Fatal(err)
	}
	if got := media.UsedBytes(); got != 0 {
		t.Fatalf("derived quota was not released: %d", got)
	}
	if _, err := media.deleteMediaByID(ctx, rec.RecordingID); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("repeated ID deletion should report not found: %v", err)
	}
	if err := media.DeleteMedia(ctx, rec.RecordingPath); err != nil {
		t.Fatalf("URI deletion is no longer idempotent: %v", err)
	}
	rec = testRecording(t, media)
	if err := media.ReserveMedia(ctx, rec.RecordingPath, 6); err != nil {
		t.Fatal(err)
	}
	if err := media.root.Remove(rec.RecordingID); err != nil {
		t.Fatal(err)
	}
	if err := media.DeleteMedia(ctx, rec.RecordingPath); err != nil {
		t.Fatal(err)
	}
	if got := media.UsedBytes(); got != 0 {
		t.Fatalf("missing media kept reserved quota: %d", got)
	}
}

func TestPrepareMediaLease(t *testing.T) {
	ctx := context.Background()
	media, err := OpenMediaStore(filepath.Join(t.TempDir(), "storage"), 0)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = media.Close() }()
	filename, uri, release, err := media.PrepareMediaWithLease(ctx, uuid.NewString())
	if err != nil {
		t.Fatal(err)
	}
	defer release()
	if _, _, err := media.DeleteMediaIfEligibleFreed(ctx, uri, alwaysEligible); !errors.Is(err, ErrMediaBusy) {
		t.Fatalf("new recording directory was not protected: %v", err)
	}
	if err := os.WriteFile(filename, []byte("source"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := media.PutMedia(ctx, uri); err != nil {
		t.Fatal(err)
	}
	if err := media.DeleteMedia(ctx, uri); !errors.Is(err, ErrMediaBusy) {
		t.Fatalf("publishing media released the lease before metadata finalization: %v", err)
	}
	release()
	release()
	if _, _, err := media.DeleteMediaIfEligibleFreed(ctx, uri, alwaysEligible); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Dir(filename)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("source-only recording directory remained: %v", err)
	}
	if got := media.UsedBytes(); got != 0 {
		t.Fatalf("source quota not reclaimed: %d", got)
	}
	cancelled, cancel := context.WithCancel(ctx)
	cancel()
	if _, _, release, err := media.PrepareMediaWithLease(cancelled, uuid.NewString()); !errors.Is(err, context.Canceled) || release != nil {
		t.Fatalf("cancelled preparation: release=%v error=%v", release != nil, err)
	}
}

func TestListMediaHandlesBadDirectories(t *testing.T) {
	_, media, dir := testStores(t)
	ctx := context.Background()

	normal := testRecording(t, media)
	if err := os.WriteFile(filepath.Join(dir, normal.RecordingID, "media.ts"), []byte("source"), 0o600); err != nil {
		t.Fatal(err)
	}

	symlinkID := uuid.NewString()
	if err := os.Mkdir(filepath.Join(dir, symlinkID), 0o700); err != nil {
		t.Fatal(err)
	}
	outside := filepath.Join(t.TempDir(), "outside.ts")
	if err := os.WriteFile(outside, []byte("keep"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, filepath.Join(dir, symlinkID, "media.ts")); err != nil {
		t.Fatal(err)
	}

	dirMediaID := uuid.NewString()
	if err := os.MkdirAll(filepath.Join(dir, dirMediaID, "media.ts"), 0o700); err != nil {
		t.Fatal(err)
	}

	var badID string
	if os.Geteuid() != 0 {
		badID = uuid.NewString()
		badDir := filepath.Join(dir, badID)
		if err := os.Mkdir(badDir, 0o700); err != nil {
			t.Fatal(err)
		}
		if err := os.Chmod(badDir, 0o000); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = os.Chmod(badDir, 0o700) })
	}

	listed, err := media.ListMedia(ctx)
	if badID != "" {
		if err == nil || !strings.Contains(err.Error(), badID) {
			t.Fatalf("ListMedia error = %v, want error naming %s", err, badID)
		}
	} else if err != nil {
		t.Fatalf("unexpected ListMedia error: %v", err)
	}
	for _, id := range []string{normal.RecordingID, symlinkID, dirMediaID} {
		if _, ok := listed[id]; !ok {
			t.Fatalf("expected %s in ListMedia result %v", id, listed)
		}
	}
	if badID != "" {
		if _, ok := listed[badID]; ok {
			t.Fatalf("unreadable directory %s should not be returned as candidate", badID)
		}
	}
}

func TestDeleteMediaFreed(t *testing.T) {
	_, media, dir := testStores(t)
	ctx := context.Background()

	// Seed a recording with source + derived media and verify DeleteMediaFreed.
	rec := testRecording(t, media)
	if err := os.WriteFile(filepath.Join(dir, rec.RecordingID, "media.ts"), []byte("123456"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := media.PutMedia(ctx, rec.RecordingPath); err != nil {
		t.Fatal(err)
	}
	if _, _, err := media.PutDerived(ctx, rec.RecordingPath, "frame-0.png", func(path string) error {
		return os.WriteFile(path, []byte("abcd"), 0o600)
	}); err != nil {
		t.Fatal(err)
	}

	release, err := media.AcquireMedia(ctx, rec.RecordingPath)
	if err != nil {
		t.Fatal(err)
	}
	if freed, err := media.DeleteMediaFreed(ctx, rec.RecordingPath); freed != 0 || !errors.Is(err, ErrMediaBusy) {
		t.Fatalf("busy DeleteMediaFreed = (%d, %v), want (0, ErrMediaBusy)", freed, err)
	}
	release()

	freed, err := media.DeleteMediaFreed(ctx, rec.RecordingPath)
	if err != nil || freed != 10 {
		t.Fatalf("DeleteMediaFreed = (%d, %v), want (10, nil)", freed, err)
	}
	if freed, err := media.DeleteMediaFreed(ctx, rec.RecordingPath); err != nil || freed != 0 {
		t.Fatalf("repeated DeleteMediaFreed = (%d, %v), want (0, nil)", freed, err)
	}

	// Seed a second recording and verify DeleteMediaIfEligibleFreed.
	rec2 := testRecording(t, media)
	if err := os.WriteFile(filepath.Join(dir, rec2.RecordingID, "media.ts"), []byte("12345"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := media.PutMedia(ctx, rec2.RecordingPath); err != nil {
		t.Fatal(err)
	}
	if _, _, err := media.PutDerived(ctx, rec2.RecordingPath, "frame-0.png", func(path string) error {
		return os.WriteFile(path, []byte("xyz"), 0o600)
	}); err != nil {
		t.Fatal(err)
	}

	if freed, deleted, err := media.DeleteMediaIfEligibleFreed(ctx, rec2.RecordingPath, func() (bool, error) {
		return false, nil
	}); err != nil || deleted || freed != 0 {
		t.Fatalf("ineligible DeleteMediaIfEligibleFreed = (%d, %v, %v), want (0, false, nil)", freed, deleted, err)
	}
	release2, err := media.AcquireMedia(ctx, rec2.RecordingPath)
	if err != nil {
		t.Fatal(err)
	}
	if freed, deleted, err := media.DeleteMediaIfEligibleFreed(ctx, rec2.RecordingPath, alwaysEligible); freed != 0 || deleted || !errors.Is(err, ErrMediaBusy) {
		t.Fatalf("busy DeleteMediaIfEligibleFreed = (%d, %v, %v), want (0, false, ErrMediaBusy)", freed, deleted, err)
	}
	release2()

	freed, deleted, err := media.DeleteMediaIfEligibleFreed(ctx, rec2.RecordingPath, alwaysEligible)
	if err != nil || !deleted || freed != 8 {
		t.Fatalf("DeleteMediaIfEligibleFreed = (%d, %v, %v), want (8, true, nil)", freed, deleted, err)
	}
	if freed, deleted, err := media.DeleteMediaIfEligibleFreed(ctx, rec2.RecordingPath, alwaysEligible); err != nil || !deleted || freed != 0 {
		t.Fatalf("repeated DeleteMediaIfEligibleFreed = (%d, %v, %v), want (0, true, nil)", freed, deleted, err)
	}
}
