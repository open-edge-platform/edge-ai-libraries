// SPDX-FileCopyrightText: Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

package retrieve

import (
	"bytes"
	"context"
	"crypto/md5"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/google/uuid"

	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/model"
	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/storage"
)

const (
	fixtureFPS    = 30
	fixtureFrames = 180
	fixtureGOP    = 45
	// sparseFixtureFrames is 6.5 minutes at 1 fps.
	sparseFixtureFrames = 390
	// testDerivedTTL differs from the disabled default to show the setting is used.
	testDerivedTTL = 7 * time.Minute
)

var (
	fixtureStart = time.Date(2026, 6, 15, 14, 12, 0, 0, time.UTC)
	fixtureEnd   = fixtureStart.Add(fixtureFrames * time.Second / fixtureFPS)
	fixtures     sync.Map
)

// fixture writes a 6 s, 30 fps H.264 MPEG-TS with a non-zero start time and
// passes it through the recorder's FFmpeg flags, as a recording's media.ts.
func fixture(t *testing.T, bFrames int) string {
	t.Helper()
	return cachedFixture(t, bFrames, fixtureFPS, fixtureFrames, fixtureGOP, bFrames)
}

// sparseFixture is a 1 fps fixture, longer than SearchLimit, whose only keyframe is its first frame.
func sparseFixture(t *testing.T) string {
	t.Helper()
	return cachedFixture(t, "sparse", 1, sparseFixtureFrames, 100000, 0)
}

func cachedFixture(t *testing.T, key any, fps, frames, gop, bFrames int) string {
	t.Helper()
	if path, ok := fixtures.Load(key); ok {
		return path.(string)
	}
	for _, tool := range []string{"ffmpeg", "ffprobe"} {
		if _, err := exec.LookPath(tool); err != nil {
			t.Skipf("%s not available", tool)
		}
	}
	dir, err := os.MkdirTemp("", "retrieve-fixture-")
	if err != nil {
		t.Fatal(err)
	}
	source, media := filepath.Join(dir, "source.ts"), filepath.Join(dir, "media.ts")
	run(t, "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
		fmt.Sprintf("testsrc2=size=160x120:rate=%d", fps), "-frames:v", strconv.Itoa(frames),
		"-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", strconv.Itoa(gop), "-keyint_min", strconv.Itoa(gop),
		"-sc_threshold", "0", "-bf", strconv.Itoa(bFrames), "-output_ts_offset", "1001.4", "-f", "mpegts", source)
	run(t, "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "mpegts", "-i", source, "-map", "0:v:0", "-an",
		"-c:v", "copy", "-copyts", "-start_at_zero", "-mpegts_copyts", "1", "-f", "mpegts", media)
	fixtures.Store(key, media)
	return media
}

func TestMain(m *testing.M) {
	code := m.Run()
	fixtures.Range(func(_, path any) bool {
		_ = os.RemoveAll(filepath.Dir(path.(string)))
		return true
	})
	os.Exit(code)
}

func run(t *testing.T, name string, args ...string) []byte {
	t.Helper()
	var stderr bytes.Buffer
	cmd := exec.Command(name, args...)
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	if err != nil {
		t.Fatalf("%s %v: %v: %s", name, args, err, stderr.String())
	}
	return out
}

type testEnv struct {
	svc           *Service
	metadataStore *storage.MetadataStore
	mediaStore    *storage.MediaStore
	media         string
}

func newEnv(t *testing.T, bFrames int) testEnv {
	t.Helper()
	return newEnvWithMedia(t, fixture(t, bFrames))
}

func newEnvWithMedia(t *testing.T, media string) testEnv {
	t.Helper()
	dir := filepath.Join(t.TempDir(), "storage")
	if err := os.Mkdir(dir, 0o700); err != nil {
		t.Fatal(err)
	}
	metadataStore, err := storage.OpenMetadataStore(dir)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = metadataStore.Close() })
	mediaStore, err := storage.OpenMediaStore(dir, 0)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = mediaStore.Close() })
	svc, err := NewService(metadataStore, mediaStore, testDerivedTTL)
	if err != nil {
		t.Fatal(err)
	}
	return testEnv{svc: svc, metadataStore: metadataStore, mediaStore: mediaStore, media: media}
}

// addRecording stores a recording of the fixture, edited by opts.
func (e testEnv) addRecording(t *testing.T, opts ...func(*model.Recording)) model.Recording {
	t.Helper()
	recordingUUID := uuid.New()
	recordingID := base64.RawURLEncoding.EncodeToString(recordingUUID[:])
	filename, uri, err := e.mediaStore.PrepareMedia(context.Background(), recordingID)
	if err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(e.media)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filename, data, 0o600); err != nil {
		t.Fatal(err)
	}
	end, expiry := fixtureEnd, time.Now().Add(time.Hour)
	rec := model.Recording{
		RecordingID: recordingID, SensorID: "cam-1", StartTS: fixtureStart, EndTS: &end, RecordingPath: uri,
		State: "ready", CreationTS: time.Now(), ExpiryTS: &expiry, Metadata: map[string]any{},
	}
	for _, opt := range opts {
		opt(&rec)
	}
	if rec, err = e.metadataStore.CreateMetadata(context.Background(), rec); err != nil {
		t.Fatal(err)
	}
	return rec
}

// frameTS is the wall time of frame n of the fixture.
func frameTS(n int) time.Time {
	return fixtureStart.Add(time.Duration(int64(n) * int64(time.Second) / fixtureFPS))
}

// pixels decodes the first frame of a file to raw RGB and hashes it.
func pixels(t *testing.T, path string, filter string) string {
	t.Helper()
	args := []string{"-hide_banner", "-loglevel", "error", "-i", path}
	if filter != "" {
		args = append(args, "-vf", filter)
	}
	args = append(args, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
	sum := md5.Sum(run(t, "ffmpeg", args...))
	return hex.EncodeToString(sum[:])
}

func referenceFrame(t *testing.T, media string, n int) string {
	return pixels(t, media, fmt.Sprintf("select=eq(n\\,%d)", n))
}

func TestFrame(t *testing.T) {
	for _, bFrames := range []int{0, 2} {
		t.Run(fmt.Sprintf("bframes=%d", bFrames), func(t *testing.T) {
			env := newEnv(t, bFrames)
			rec := env.addRecording(t)
			cases := []struct {
				name   string
				ts     time.Time
				match  string
				format string
				want   int
				exact  bool
			}{
				{"first frame exact", frameTS(0), "exact", "png", 0, true},
				{"just after first frame", frameTS(0).Add(10 * time.Millisecond), "nearest", "png", 0, false},
				{"before keyframe", frameTS(44).Add(5 * time.Millisecond), "nearest", "png", 44, false},
				{"keyframe exact", frameTS(45), "exact", "png", 45, true},
				{"after keyframe", frameTS(46).Add(-5 * time.Millisecond), "nearest", "png", 46, false},
				{"mid GOP", frameTS(100), "exact", "png", 100, true},
				{"tie picks earlier", fixtureStart.Add(83333333), "nearest", "png", 2, false},
				{"last frame", frameTS(fixtureFrames - 1).Add(30 * time.Millisecond), "nearest", "png", fixtureFrames - 1, false},
				{"jpeg", frameTS(120), "nearest", "jpeg", 120, true},
			}
			for _, tc := range cases {
				t.Run(tc.name, func(t *testing.T) {
					media, err := env.svc.Frame(context.Background(), rec.RecordingID, tc.ts, tc.format, tc.match)
					if err != nil {
						t.Fatal(err)
					}
					if !media.Result.StartTS.Equal(frameTS(tc.want)) || media.ExactMatch != tc.exact {
						t.Fatalf("got frame at %v exact=%v, want %v exact=%v", media.Result.StartTS, media.ExactMatch, frameTS(tc.want), tc.exact)
					}
					if !media.Result.RequestedStartTS.Equal(tc.ts) || media.Result.EndTS != nil ||
						media.Result.RequestedEndTS != nil {
						t.Fatalf("unexpected result %+v", media.Result)
					}
					if tc.format == "png" {
						if got, want := pixels(t, media.Path, ""), referenceFrame(t, env.media, tc.want); got != want {
							t.Fatalf("frame pixels differ from frame %d", tc.want)
						}
					}
				})
			}
		})
	}
}

func TestFrameErrors(t *testing.T) {
	env := newEnv(t, 0)
	rec := env.addRecording(t)
	recording := env.addRecording(t, func(r *model.Recording) { r.State = "finalizing" })
	expired := env.addRecording(t, func(r *model.Recording) { past := time.Now().Add(-time.Second); r.ExpiryTS = &past })
	deleted := env.addRecording(t)
	if err := env.mediaStore.DeleteMedia(context.Background(), deleted.RecordingPath); err != nil {
		t.Fatal(err)
	}
	cases := []struct {
		name   string
		id     string
		ts     time.Time
		format string
		match  string
		want   error
	}{
		{"before start", rec.RecordingID, fixtureStart.Add(-time.Nanosecond), "jpeg", "nearest", ErrNotCovered},
		{"at end", rec.RecordingID, fixtureEnd, "jpeg", "nearest", ErrNotCovered},
		{"exact missing", rec.RecordingID, frameTS(10).Add(5 * time.Millisecond), "jpeg", "exact", ErrFrameNotFound},
		{"finalizing", recording.RecordingID, fixtureStart, "jpeg", "nearest", ErrNotReady},
		{"expired", expired.RecordingID, fixtureStart, "jpeg", "nearest", ErrNotFound},
		{"unknown", uuid.NewString(), fixtureStart, "jpeg", "nearest", ErrNotFound},
		{"media deleted", deleted.RecordingID, fixtureStart, "jpeg", "nearest", ErrNotFound},
		{"bad format", rec.RecordingID, fixtureStart, "mp4", "nearest", ErrInvalidRequest},
		{"bad match", rec.RecordingID, fixtureStart, "jpeg", "closest", ErrInvalidRequest},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := env.svc.Frame(context.Background(), tc.id, tc.ts, tc.format, tc.match); !errors.Is(err, tc.want) {
				t.Fatalf("got %v, want %v", err, tc.want)
			}
		})
	}
}

func TestFrameLiveRecording(t *testing.T) {
	env := newEnv(t, 0)
	rec := env.addRecording(t, func(r *model.Recording) { r.State, r.EndTS = "recording", nil })

	requested := frameTS(90).Add(5 * time.Millisecond)
	media, err := env.svc.Frame(context.Background(), rec.RecordingID, requested, "png", "nearest")
	if err != nil {
		t.Fatal(err)
	}
	if !media.Result.StartTS.Equal(frameTS(90)) || media.ExactMatch {
		t.Fatalf("unexpected live frame result %+v", media.Result)
	}
	if got, want := pixels(t, media.Path, ""), referenceFrame(t, env.media, 90); got != want {
		t.Fatal("live frame pixels differ from frame 90")
	}

	if _, err := env.svc.Frame(context.Background(), rec.RecordingID, fixtureEnd, "jpeg", "nearest"); !errors.Is(err, ErrNotCovered) {
		t.Fatalf("frame beyond live coverage: got %v, want ErrNotCovered", err)
	}
	if _, err := env.svc.Frame(context.Background(), rec.RecordingID, fixtureEnd.Add(time.Hour), "jpeg", "nearest"); !errors.Is(err, ErrNotCovered) {
		t.Fatalf("frame far beyond live coverage: got %v, want ErrNotCovered", err)
	}
}

func TestFixedLengthLiveRecording(t *testing.T) {
	env := newEnv(t, 0)
	plannedEnd := fixtureEnd.Add(time.Minute)
	rec := env.addRecording(t, func(r *model.Recording) { r.State, r.EndTS = "recording", &plannedEnd })
	ctx := context.Background()

	frame, err := env.svc.Frame(ctx, rec.RecordingID, frameTS(90), "png", "exact")
	if err != nil {
		t.Fatalf("frame: %v", err)
	}
	if pixels(t, frame.Path, "") != referenceFrame(t, env.media, 90) {
		t.Fatal("frame pixels differ from frame 90")
	}
	if _, err := env.svc.Clip(ctx, rec.RecordingID, frameTS(50), 2*time.Second, "mp4"); err != nil {
		t.Fatalf("clip: %v", err)
	}
	if _, err := env.svc.Frame(ctx, rec.RecordingID, fixtureEnd, "jpeg", "nearest"); !errors.Is(err, ErrNotCovered) {
		t.Fatalf("frame past the written media: got %v, want ErrNotCovered", err)
	}
}

func TestBusy(t *testing.T) {
	env := newEnv(t, 0)
	rec := env.addRecording(t)
	for range maxConcurrentExtractions {
		env.svc.slots <- struct{}{}
	}
	if _, err := env.svc.Frame(context.Background(), rec.RecordingID, fixtureStart, "jpeg", "nearest"); !errors.Is(err, ErrBusy) {
		t.Fatalf("frame: got %v, want ErrBusy", err)
	}
	if _, err := env.svc.Clip(context.Background(), rec.RecordingID, fixtureStart, time.Second, "mp4"); !errors.Is(err, ErrBusy) {
		t.Fatalf("clip: got %v, want ErrBusy", err)
	}
	<-env.svc.slots
	if _, err := env.svc.Frame(context.Background(), rec.RecordingID, fixtureStart, "jpeg", "nearest"); err != nil {
		t.Fatalf("frame after a slot freed: %v", err)
	}
}

type probedClip struct {
	frames   int
	firstKey bool
}

func probeClip(t *testing.T, path string) probedClip {
	t.Helper()
	out := strings.TrimSpace(string(run(t, "ffprobe", "-v", "error", "-select_streams", "v:0",
		"-show_entries", "packet=flags", "-of", "csv=p=0", path)))
	lines := strings.Split(out, "\n")
	return probedClip{frames: len(lines), firstKey: strings.HasPrefix(lines[0], "K")}
}

func TestClip(t *testing.T) {
	env := newEnv(t, 0)
	rec := env.addRecording(t)
	cases := []struct {
		name      string
		start     time.Time
		duration  time.Duration
		wantStart int
		frames    int
		exact     bool
	}{
		// Frames 45..110 lie before start+duration.
		{"mid GOP starts on keyframe", frameTS(50).Add(time.Millisecond), 2 * time.Second, 45, 66, false},
		{"on keyframe", frameTS(90), time.Second, 90, 30, true},
		{"whole recording", fixtureStart, fixtureEnd.Sub(fixtureStart), 0, fixtureFrames, true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			media, err := env.svc.Clip(context.Background(), rec.RecordingID, tc.start, tc.duration, "mp4")
			if err != nil {
				t.Fatal(err)
			}
			end := tc.start.Add(tc.duration)
			if !media.Result.StartTS.Equal(frameTS(tc.wantStart)) || media.ExactMatch != tc.exact ||
				media.Result.EndTS == nil || !media.Result.EndTS.Equal(end) ||
				media.Result.RequestedEndTS == nil || !media.Result.RequestedEndTS.Equal(end) {
				t.Fatalf("unexpected result %+v exact=%v", media.Result, media.ExactMatch)
			}
			got := probeClip(t, media.Path)
			if got.frames != tc.frames || !got.firstKey {
				t.Fatalf("clip has %d frames, first keyframe=%v; want %d frames from a keyframe", got.frames, got.firstKey, tc.frames)
			}
			if pixels(t, media.Path, "") != referenceFrame(t, env.media, tc.wantStart) {
				t.Fatalf("clip does not start with frame %d", tc.wantStart)
			}
		})
	}
	for _, tc := range []struct {
		name     string
		start    time.Time
		duration time.Duration
		want     error
	}{
		{"before start", fixtureStart.Add(-time.Millisecond), time.Second, ErrNotCovered},
		{"past end", frameTS(150), 2 * time.Second, ErrNotCovered},
		{"zero duration", fixtureStart, 0, ErrInvalidRequest},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := env.svc.Clip(context.Background(), rec.RecordingID, tc.start, tc.duration, "mp4"); !errors.Is(err, tc.want) {
				t.Fatalf("got %v, want %v", err, tc.want)
			}
		})
	}
}

func TestClipLiveRecording(t *testing.T) {
	env := newEnv(t, 0)
	rec := env.addRecording(t, func(r *model.Recording) { r.State, r.EndTS = "recording", nil })
	start, duration := frameTS(50), 2*time.Second

	media, err := env.svc.Clip(context.Background(), rec.RecordingID, start, duration, "mp4")
	if err != nil {
		t.Fatal(err)
	}
	if media.Result.RequestedEndTS == nil || !media.Result.RequestedEndTS.Equal(start.Add(duration)) {
		t.Fatalf("unexpected live clip result %+v", media.Result)
	}
	if got := probeClip(t, media.Path); got.frames == 0 || !got.firstKey {
		t.Fatalf("live clip has %d frames, first keyframe=%v", got.frames, got.firstKey)
	}

	lastFrame := frameTS(fixtureFrames - 1)
	if _, err := env.svc.Clip(context.Background(), rec.RecordingID, start, lastFrame.Sub(start), "mp4"); !errors.Is(err, ErrNotCovered) {
		t.Fatalf("clip without a frame after its end: got %v, want ErrNotCovered", err)
	}
}

// truncatedFixture copies the first limit bytes of the fixture, like a
// recording that FFmpeg is still writing.
func truncatedFixture(t *testing.T, bFrames, limit int) string {
	t.Helper()
	data, err := os.ReadFile(fixture(t, bFrames))
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "media.ts")
	if err := os.WriteFile(path, data[:limit], 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

// midPacketCut is a byte limit that ends inside a TS packet.
func midPacketCut(t *testing.T, bFrames, percent int) int {
	t.Helper()
	info, err := os.Stat(fixture(t, bFrames))
	if err != nil {
		t.Fatal(err)
	}
	return int(info.Size())*percent/100 + 100
}

// beforeBFramesCut is a byte limit that holds a frame but not the earlier
// frames that follow it in the file.
func beforeBFramesCut(t *testing.T, bFrames int) int {
	t.Helper()
	out := strings.Fields(string(run(t, "ffprobe", "-v", "error", "-select_streams", "v:0",
		"-show_entries", "packet=pts,pos", "-of", "csv=p=0", fixture(t, bFrames))))
	newestPTS := int64(-1)
	for i, line := range out {
		fields := strings.Split(line, ",")
		pts, _ := strconv.ParseInt(fields[0], 10, 64)
		pos, _ := strconv.Atoi(fields[1])
		if i > 60 && pts < newestPTS {
			return pos
		}
		newestPTS = max(newestPTS, pts)
	}
	t.Fatal("fixture has no B-frames")
	return 0
}

func TestLiveFrameSparseCoverage(t *testing.T) {
	env := newEnvWithMedia(t, sparseFixture(t))
	rec := env.addRecording(t, func(rec *model.Recording) { rec.State, rec.EndTS = "recording", nil })
	frame, err := env.svc.Frame(context.Background(), rec.RecordingID, fixtureStart, "jpeg", "exact")
	if err != nil {
		t.Fatal(err)
	}
	if !frame.Result.StartTS.Equal(fixtureStart) {
		t.Fatalf("got %v, want %v", frame.Result.StartTS, fixtureStart)
	}
}

func TestLiveRecordingTruncatedTail(t *testing.T) {
	env := newEnvWithMedia(t, truncatedFixture(t, 0, midPacketCut(t, 0, 60)))
	rec := env.addRecording(t, func(r *model.Recording) { r.State, r.EndTS = "recording", nil })
	tl, err := newTimeline(context.Background(), env.svc.ffprobe, env.media, fixtureStart)
	if err != nil {
		t.Fatal(err)
	}
	packets, err := tl.window(context.Background(), fixtureStart, fixtureEnd)
	if err != nil {
		t.Fatal(err)
	}
	lastTS := tl.wall(packets[len(packets)-1].PTS)
	lastIndex := int((lastTS.Sub(fixtureStart)*fixtureFPS + time.Second/2) / time.Second)

	if _, err := env.svc.Frame(context.Background(), rec.RecordingID, lastTS, "png", "nearest"); !errors.Is(err, ErrNotCovered) {
		t.Fatalf("frame %d at the truncated tail: got %v, want ErrNotCovered", lastIndex, err)
	}
	if _, err := env.svc.Frame(context.Background(), rec.RecordingID, lastTS.Add(-time.Millisecond), "png", "nearest"); !errors.Is(err, ErrNotCovered) {
		t.Fatalf("frame nearest to the truncated tail: got %v, want ErrNotCovered", err)
	}
	media, err := env.svc.Frame(context.Background(), rec.RecordingID, frameTS(lastIndex-1), "png", "exact")
	if err != nil {
		t.Fatal(err)
	}
	if pixels(t, media.Path, "") != referenceFrame(t, fixture(t, 0), lastIndex-1) {
		t.Fatalf("frame %d before the truncated tail is corrupt", lastIndex-1)
	}
	if _, err := env.svc.Frame(context.Background(), rec.RecordingID, frameTS(fixtureFrames-1), "png", "nearest"); !errors.Is(err, ErrNotCovered) {
		t.Fatalf("frame beyond the truncated tail: got %v, want ErrNotCovered", err)
	}
	if _, err := env.svc.Clip(context.Background(), rec.RecordingID, frameTS(0), lastTS.Sub(frameTS(0)), "mp4"); !errors.Is(err, ErrNotCovered) {
		t.Fatalf("clip ending at the truncated tail: got %v, want ErrNotCovered", err)
	}
}

func TestLiveRecordingStartup(t *testing.T) {
	ctx := context.Background()
	env := newEnv(t, 0)
	rec := env.addRecording(t, func(rec *model.Recording) { rec.State, rec.EndTS = "recording", nil })
	path, err := env.mediaStore.OpenMedia(ctx, rec.RecordingPath)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		name string
		data []byte
		want error
	}{
		{"missing", nil, ErrNotCovered},
		{"empty", []byte{}, ErrNotCovered},
		{"malformed", []byte("invalid media"), ErrExtraction},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if tc.data != nil {
				if err := os.WriteFile(path, tc.data, 0o600); err != nil {
					t.Fatal(err)
				}
			}
			if _, err := env.svc.Frame(ctx, rec.RecordingID, fixtureStart, "jpeg", "nearest"); !errors.Is(err, tc.want) {
				t.Errorf("frame: got %v, want %v", err, tc.want)
			}
			if _, err := env.svc.Clip(ctx, rec.RecordingID, fixtureStart, time.Second, "mp4"); !errors.Is(err, tc.want) {
				t.Errorf("clip: got %v, want %v", err, tc.want)
			}
		})
	}
}

// TestLiveMatchesFinished checks that anything served from a growing file is
// the same as what the finished file serves, with and without B-frames.
func TestLiveMatchesFinished(t *testing.T) {
	ctx := context.Background()
	cuts := []struct {
		name    string
		bFrames int
		limit   func(t *testing.T) int
	}{
		{"bframes=0 mid packet 40%", 0, func(t *testing.T) int { return midPacketCut(t, 0, 40) }},
		{"bframes=2 mid packet 70%", 2, func(t *testing.T) int { return midPacketCut(t, 2, 70) }},
		{"bframes=2 before the B-frames", 2, func(t *testing.T) int { return beforeBFramesCut(t, 2) }},
	}
	for _, cut := range cuts {
		t.Run(cut.name, func(t *testing.T) {
			finished := newEnv(t, cut.bFrames)
			finishedRec := finished.addRecording(t)
			live := newEnvWithMedia(t, truncatedFixture(t, cut.bFrames, cut.limit(t)))
			liveRec := live.addRecording(t, func(r *model.Recording) { r.State, r.EndTS = "recording", nil })
			tl, err := newTimeline(ctx, live.svc.ffprobe, live.media, fixtureStart)
			if err != nil {
				t.Fatal(err)
			}
			packets, err := tl.window(ctx, fixtureStart, fixtureEnd)
			if err != nil {
				t.Fatal(err)
			}
			present := map[int]bool{}
			lastIndex := 0
			for _, p := range packets {
				n := int((tl.wall(p.PTS).Sub(fixtureStart)*fixtureFPS + time.Second/2) / time.Second)
				present[n] = true
				lastIndex = max(lastIndex, n)
			}
			frames, clips, missing := 0, 0, 0
			for n := lastIndex - 10; n <= lastIndex+1; n++ {
				if !present[n] {
					missing++
				}
				edge := frameTS(n)
				for _, offset := range []time.Duration{-10 * time.Millisecond, 0, 10 * time.Millisecond} {
					ts := edge.Add(offset)
					got, err := live.svc.Frame(ctx, liveRec.RecordingID, ts, "jpeg", "nearest")
					if errors.Is(err, ErrNotCovered) {
						continue
					}
					if err != nil {
						t.Fatalf("live frame at %v: %v", ts, err)
					}
					frames++
					want, err := finished.svc.Frame(ctx, finishedRec.RecordingID, ts, "jpeg", "nearest")
					if err != nil {
						t.Fatal(err)
					}
					if !got.Result.StartTS.Equal(want.Result.StartTS) {
						t.Errorf("frame at %s: live served %s, finished serves %s", ts.Format("05.000"),
							got.Result.StartTS.Format("05.000"), want.Result.StartTS.Format("05.000"))
					}
				}
				start := frameTS(0)
				got, err := live.svc.Clip(ctx, liveRec.RecordingID, start, edge.Sub(start), "mp4")
				if errors.Is(err, ErrNotCovered) {
					continue
				}
				if err != nil {
					t.Fatalf("live clip to %v: %v", edge, err)
				}
				clips++
				want, err := finished.svc.Clip(ctx, finishedRec.RecordingID, start, edge.Sub(start), "mp4")
				if err != nil {
					t.Fatal(err)
				}
				if g, w := probeClip(t, got.Path).frames, probeClip(t, want.Path).frames; g != w {
					t.Errorf("clip to %s: live has %d frames, finished has %d", edge.Format("05.000"), g, w)
				}
			}
			if frames == 0 || clips == 0 {
				t.Fatalf("expected live comparisons for both media types, got %d frames and %d clips", frames, clips)
			}
			t.Logf("compared %d frames and %d clips; %d frame positions were not yet written", frames, clips, missing)
		})
	}
}

// TestSearchLimit shows that a frame or clip whose keyframe lies more than
// SearchLimit before it fails fast instead of reading from the recording start.
func TestSearchLimit(t *testing.T) {
	env := newEnvWithMedia(t, sparseFixture(t))
	rec := env.addRecording(t, func(r *model.Recording) {
		end := fixtureStart.Add(sparseFixtureFrames * time.Second)
		r.EndTS = &end
	})
	near, far := fixtureStart.Add(4*time.Minute+30*time.Second), fixtureStart.Add(5*time.Minute+30*time.Second)

	frame, err := env.svc.Frame(context.Background(), rec.RecordingID, near, "png", "exact")
	if err != nil || !frame.Result.StartTS.Equal(near) {
		t.Fatalf("frame within the limit: got %+v, %v", frame.Result, err)
	}
	if pixels(t, frame.Path, "") != referenceFrame(t, env.media, 270) {
		t.Fatal("frame within the limit has the wrong pixels")
	}
	clip, err := env.svc.Clip(context.Background(), rec.RecordingID, near, time.Second, "mp4")
	if err != nil || !clip.Result.StartTS.Equal(fixtureStart) {
		t.Fatalf("clip within the limit: got %+v, %v", clip.Result, err)
	}

	for _, match := range []string{"nearest", "exact"} {
		if _, err := env.svc.Frame(context.Background(), rec.RecordingID, far, "jpeg", match); !errors.Is(err, ErrBeyondSearchLimit) {
			t.Fatalf("frame %s beyond the limit: got %v, want ErrBeyondSearchLimit", match, err)
		}
	}
	if _, err := env.svc.Clip(context.Background(), rec.RecordingID, far, time.Second, "mp4"); !errors.Is(err, ErrBeyondSearchLimit) {
		t.Fatalf("clip beyond the limit: got %v, want ErrBeyondSearchLimit", err)
	}
}

func modTime(t *testing.T, path string) time.Time {
	t.Helper()
	info, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)
	}
	return info.ModTime()
}

func TestNewServiceRejectsNegativeTTL(t *testing.T) {
	for _, ttl := range []time.Duration{-time.Minute} {
		if _, err := NewService(nil, nil, ttl); !errors.Is(err, ErrInvalidRequest) {
			t.Fatalf("TTL %v: got %v, want ErrInvalidRequest", ttl, err)
		}
	}
}

func TestDerivedTTLDisabled(t *testing.T) {
	env := newEnv(t, 0)
	svc, err := NewService(env.metadataStore, env.mediaStore, 0)
	if err != nil {
		t.Fatal(err)
	}
	env.svc = svc
	rec := env.addRecording(t, func(r *model.Recording) { r.ExpiryTS = nil })
	ctx := context.Background()

	first, err := env.svc.Frame(ctx, rec.RecordingID, frameTS(30), "jpeg", "nearest")
	if err != nil {
		t.Fatal(err)
	}
	if first.Result.ExpiryTS != nil {
		t.Fatalf("expiry %v, want no expiry", first.Result.ExpiryTS)
	}

	old := time.Now().Add(-24 * time.Hour)
	if err := os.Chtimes(first.Path, old, old); err != nil {
		t.Fatal(err)
	}
	again, err := env.svc.Frame(ctx, rec.RecordingID, frameTS(30), "jpeg", "nearest")
	if err != nil {
		t.Fatal(err)
	}
	if again.Path != first.Path || !modTime(t, again.Path).Equal(old) || again.Result.ExpiryTS != nil {
		t.Fatal("derived media was not reused without a TTL")
	}
	file, info, err := env.svc.OpenMedia(ctx, rec.RecordingID, first.Name)
	if err != nil {
		t.Fatal(err)
	}
	_ = file.Close()
	if info.ExpiryTS != nil {
		t.Fatalf("media expiry %v, want no expiry", info.ExpiryTS)
	}

	recordExpiry := time.Now().Add(time.Hour).UTC()
	expiringRecording := env.addRecording(t, func(r *model.Recording) { r.ExpiryTS = &recordExpiry })
	expiringMedia, err := env.svc.Frame(ctx, expiringRecording.RecordingID, frameTS(30), "jpeg", "nearest")
	if err != nil {
		t.Fatal(err)
	}
	if expiringMedia.Result.ExpiryTS != nil {
		t.Fatalf("expiry %v, want no derived-media expiry", expiringMedia.Result.ExpiryTS)
	}
	env.svc.now = func() time.Time { return recordExpiry }
	file, _, err = env.svc.OpenMedia(ctx, expiringRecording.RecordingID, expiringMedia.Name)
	if err != nil {
		t.Fatalf("derived media expired with recording: %v", err)
	}
	_ = file.Close()
	if err := env.mediaStore.DeleteSourceMedia(ctx, expiringRecording.RecordingPath); err != nil {
		t.Fatal(err)
	}
	if err := env.metadataStore.DeleteMetadata(ctx, expiringRecording.RecordingID); err != nil {
		t.Fatal(err)
	}
	file, _, err = env.svc.OpenMedia(ctx, expiringRecording.RecordingID, expiringMedia.Name)
	if err != nil {
		t.Fatalf("derived media unavailable after recording expiry cleanup: %v", err)
	}
	_ = file.Close()
}

func TestDerivedTTL(t *testing.T) {
	env := newEnv(t, 0)
	rec := env.addRecording(t)
	ctx := context.Background()

	first, err := env.svc.Frame(ctx, rec.RecordingID, frameTS(30), "jpeg", "nearest")
	if err != nil {
		t.Fatal(err)
	}
	created := modTime(t, first.Path)
	if first.Result.ExpiryTS == nil || !first.Result.ExpiryTS.Equal(created.Add(testDerivedTTL)) {
		t.Fatalf("expiry %v, want mtime+%v = %v", first.Result.ExpiryTS, testDerivedTTL, created.Add(testDerivedTTL))
	}

	// A fresh file is reused as is.
	old := created.Add(-time.Minute)
	if err := os.Chtimes(first.Path, old, old); err != nil {
		t.Fatal(err)
	}
	again, err := env.svc.Frame(ctx, rec.RecordingID, frameTS(30), "jpeg", "nearest")
	if err != nil {
		t.Fatal(err)
	}
	if again.Path != first.Path || !modTime(t, again.Path).Equal(old) || again.Result.ExpiryTS == nil ||
		!again.Result.ExpiryTS.Equal(old.Add(testDerivedTTL).UTC()) {
		t.Fatal("cached frame was not reused with its original TTL")
	}

	file, info, err := env.svc.OpenMedia(ctx, rec.RecordingID, first.Name)
	if err != nil {
		t.Fatal(err)
	}
	_ = file.Close()
	if info.ContentType != "image/jpeg" || info.ExpiryTS == nil || !info.ExpiryTS.Equal(*again.Result.ExpiryTS) {
		t.Fatalf("unexpected media info %+v", info)
	}

	// An expired file is refused, then cut again with a new TTL.
	stale := time.Now().Add(-testDerivedTTL - time.Second)
	if err := os.Chtimes(first.Path, stale, stale); err != nil {
		t.Fatal(err)
	}
	if _, _, err := env.svc.OpenMedia(ctx, rec.RecordingID, first.Name); !errors.Is(err, ErrMediaNotFound) {
		t.Fatalf("expired media: got %v, want ErrMediaNotFound", err)
	}
	renewed, err := env.svc.Frame(ctx, rec.RecordingID, frameTS(30), "jpeg", "nearest")
	if err != nil {
		t.Fatal(err)
	}
	if !modTime(t, renewed.Path).After(stale.Add(testDerivedTTL)) {
		t.Fatal("expired frame was not cut again")
	}

	// Unknown names, traversal and media.ts itself are not served.
	for _, name := range []string{"frame-1.jpeg", "../media.ts", "media.ts", "frame-1.gif", ".tmp-1.jpeg"} {
		if _, _, err := env.svc.OpenMedia(ctx, rec.RecordingID, name); !errors.Is(err, ErrMediaNotFound) {
			t.Fatalf("%q: got %v, want ErrMediaNotFound", name, err)
		}
	}
}

func TestDerivedTTLIndependentOfRecordingExpiry(t *testing.T) {
	env := newEnv(t, 0)
	soon := time.Now().Add(2 * time.Minute).UTC()
	rec := env.addRecording(t, func(r *model.Recording) { r.ExpiryTS = &soon })
	ctx := context.Background()

	media, err := env.svc.Clip(ctx, rec.RecordingID, fixtureStart, time.Second, "mp4")
	if err != nil {
		t.Fatal(err)
	}
	wantExpiry := modTime(t, media.Path).Add(testDerivedTTL).UTC()
	if media.Result.ExpiryTS == nil || !media.Result.ExpiryTS.Equal(wantExpiry) {
		t.Fatalf("expiry %v, want derived TTL %v", media.Result.ExpiryTS, wantExpiry)
	}
	file, info, err := env.svc.OpenMedia(ctx, rec.RecordingID, media.Name)
	if err != nil {
		t.Fatal(err)
	}
	if body, _ := io.ReadAll(file); len(body) == 0 || info.ContentType != "video/mp4" ||
		info.ExpiryTS == nil || !info.ExpiryTS.Equal(wantExpiry) {
		t.Fatalf("unexpected media %+v (%d bytes)", info, len(body))
	}
	_ = file.Close()

	// The recording expires first, but the clip remains available until its TTL.
	env.svc.now = func() time.Time { return soon }
	file, info, err = env.svc.OpenMedia(ctx, rec.RecordingID, media.Name)
	if err != nil || info.ExpiryTS == nil || !info.ExpiryTS.Equal(wantExpiry) {
		t.Fatalf("derived media unavailable at recording expiry: %+v %v", info, err)
	}
	_ = file.Close()
	if _, err := env.svc.Clip(ctx, rec.RecordingID, fixtureStart, time.Second, "mp4"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("got %v, want ErrNotFound", err)
	}
	if err := env.mediaStore.DeleteSourceMedia(ctx, rec.RecordingPath); err != nil {
		t.Fatal(err)
	}
	if err := env.metadataStore.DeleteMetadata(ctx, rec.RecordingID); err != nil {
		t.Fatal(err)
	}
	file, _, err = env.svc.OpenMedia(ctx, rec.RecordingID, media.Name)
	if err != nil {
		t.Fatalf("derived media unavailable after recording cleanup: %v", err)
	}
	_ = file.Close()
}

func TestDeleteMediaRemovesDerived(t *testing.T) {
	env := newEnv(t, 0)
	rec := env.addRecording(t)
	media, err := env.svc.Frame(context.Background(), rec.RecordingID, fixtureStart, "jpeg", "nearest")
	if err != nil {
		t.Fatal(err)
	}
	if err := env.mediaStore.DeleteMedia(context.Background(), rec.RecordingPath); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Dir(media.Path)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("derived directory survived deletion: %v", err)
	}
}

func TestCancelledExtraction(t *testing.T) {
	env := newEnv(t, 0)
	rec := env.addRecording(t)
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := env.svc.Clip(ctx, rec.RecordingID, fixtureStart, time.Second, "mp4"); !errors.Is(err, context.Canceled) {
		t.Fatalf("got %v, want context.Canceled", err)
	}
	entries, _ := os.ReadDir(filepath.Join(filepath.Dir(strings.TrimPrefix(rec.RecordingPath, "file://")), "derived"))
	for _, entry := range entries {
		if strings.HasPrefix(entry.Name(), ".tmp-") {
			t.Fatalf("temporary file %s left behind", entry.Name())
		}
	}
}
