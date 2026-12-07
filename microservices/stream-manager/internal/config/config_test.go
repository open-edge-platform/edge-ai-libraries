// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

package config

import (
	"bytes"
	"encoding/json"
	"errors"
	"log/slog"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"
)

// chdir switches the working directory for the duration of the test, since
// Load reads DefaultConfigFile ("config.json") relative to the process's CWD.
func chdir(t *testing.T, dir string) {
	t.Helper()
	wd, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Chdir(dir); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := os.Chdir(wd); err != nil {
			t.Fatal(err)
		}
	})
}

func TestLoadDefaults(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("SM_DATA_DIR", "")
	// No config.json in this directory, so Load must fall back to defaults.
	chdir(t, t.TempDir())

	cfg, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	want := Config{
		HTTPAddr: DefaultHTTPAddr, BufferLength: DefaultBufferLength, BufferDir: DefaultBufferDir,
		StorageDir:           filepath.Join(home, ".local/share/stream-manager"),
		ConcurrentRecorders:  15,
		RecordingStorageSize: int64(DefaultStorageSize),
	}
	if cfg != want {
		t.Fatalf("defaults: got %+v, want %+v", cfg, want)
	}
}

func TestLoadDataDirOverride(t *testing.T) {
	t.Setenv("SM_DATA_DIR", "/srv/stream-manager-data")
	chdir(t, t.TempDir())

	cfg, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	if cfg.StorageDir != "/srv/stream-manager-data" {
		t.Fatalf("StorageDir = %q, want override from SM_DATA_DIR", cfg.StorageDir)
	}
}

func TestLoadConfigFileEnvOverride(t *testing.T) {
	t.Setenv("SM_DATA_DIR", "")
	// Put a config.json in the CWD that must be ignored in favor of the one
	// named by SM_CONFIG_FILE, which can live anywhere on disk.
	cwd := t.TempDir()
	chdir(t, cwd)
	if err := os.WriteFile(filepath.Join(cwd, DefaultConfigFile), []byte(`{"HTTPAddr": "127.0.0.1:1"}`), 0o600); err != nil {
		t.Fatal(err)
	}

	elsewhere := t.TempDir()
	configPath := filepath.Join(elsewhere, "custom-config.json")
	if err := os.WriteFile(configPath, []byte(`{"HTTPAddr": "127.0.0.1:2"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("SM_CONFIG_FILE", configPath)

	cfg, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	if cfg.HTTPAddr != "127.0.0.1:2" {
		t.Fatalf("HTTPAddr = %q, want the file named by SM_CONFIG_FILE to be used", cfg.HTTPAddr)
	}
}

func TestLoadFromConfigFile(t *testing.T) {
	t.Setenv("SM_DATA_DIR", "")
	dir := t.TempDir()
	chdir(t, dir)

	const body = `{
		"HTTPAddr": "127.0.0.1:9000",
		"BufferLength": 60,
		"StorageDir": "/srv/sm-storage",
		"ConcurrentRecorders": 4,
		"RecordingStorageSize": 6000,
		"RetentionDays": 7,
		"CleanupSchedule": "0 3 * * *"
	}`
	if err := os.WriteFile(filepath.Join(dir, DefaultConfigFile), []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}

	cfg, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	want := Config{
		HTTPAddr: "127.0.0.1:9000", BufferLength: 60 * time.Second, BufferDir: DefaultBufferDir,
		StorageDir: "/srv/sm-storage", ConcurrentRecorders: 4, RecordingStorageSize: 6000 << 30,
		RetentionDays: 7, CleanupSchedule: "0 3 * * *",
	}
	if cfg != want {
		t.Fatalf("config file load: got %+v, want %+v", cfg, want)
	}
}

func TestLoadRejectsInvalidConfigFile(t *testing.T) {
	t.Setenv("SM_CONFIG_FILE", "")
	t.Setenv("SM_DATA_DIR", "")
	t.Setenv("SM_HTTP_ADDR", "")

	for _, tt := range []struct {
		name  string
		body  string
		field string
	}{
		{
			name: "malformed JSON",
			body: `{"BufferLength": 30,`,
		},
		{
			name:  "storage size has wrong type",
			body:  `{"BufferLength": 30, "RecordingStorageSize": "big"}`,
			field: "RecordingStorageSize",
		},
		{
			name:  "buffer length has wrong type",
			body:  `{"BufferLength": "30", "RecordingStorageSize": 10}`,
			field: "BufferLength",
		},
	} {
		t.Run(tt.name, func(t *testing.T) {
			dir := t.TempDir()
			chdir(t, dir)
			if err := os.WriteFile(filepath.Join(dir, DefaultConfigFile), []byte(tt.body), 0o600); err != nil {
				t.Fatal(err)
			}

			cfg, err := Load()
			if tt.field == "" {
				var syntaxError *json.SyntaxError
				if !errors.As(err, &syntaxError) {
					t.Fatalf("Load error = %v, want *json.SyntaxError", err)
				}
			} else {
				var typeError *json.UnmarshalTypeError
				if !errors.As(err, &typeError) {
					t.Fatalf("Load error = %v, want *json.UnmarshalTypeError", err)
				}
				if typeError.Field != tt.field {
					t.Fatalf("error field = %q, want %q", typeError.Field, tt.field)
				}
			}
			if cfg != (Config{}) {
				t.Fatalf("Load returned %+v after a decoding error, want an empty configuration", cfg)
			}
		})
	}
}

func TestLoadDataDirOverridesConfigFile(t *testing.T) {
	dir := t.TempDir()
	chdir(t, dir)

	const body = `{"StorageDir": "/srv/sm-storage"}`
	if err := os.WriteFile(filepath.Join(dir, DefaultConfigFile), []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("SM_DATA_DIR", "/override/data")

	cfg, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	if cfg.StorageDir != "/override/data" {
		t.Fatalf("StorageDir = %q, want SM_DATA_DIR to win over config.json", cfg.StorageDir)
	}
}

func TestLoadHTTPAddrOverridesConfigFile(t *testing.T) {
	dir := t.TempDir()
	chdir(t, dir)

	const body = `{"HTTPAddr": "127.0.0.1:9000"}`
	if err := os.WriteFile(filepath.Join(dir, DefaultConfigFile), []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("SM_HTTP_ADDR", ":8080")

	cfg, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	if cfg.HTTPAddr != ":8080" {
		t.Fatalf("HTTPAddr = %q, want SM_HTTP_ADDR to win over config.json", cfg.HTTPAddr)
	}
}

func TestLoadInvalidBufferLength(t *testing.T) {
	dir := t.TempDir()
	chdir(t, dir)

	for _, seconds := range []int64{1, 301} {
		body := `{"BufferLength": ` + strconv.FormatInt(seconds, 10) + `}`
		if err := os.WriteFile(filepath.Join(dir, DefaultConfigFile), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
		if _, err := Load(); err == nil {
			t.Fatalf("accepted out-of-range BufferLength %d seconds", seconds)
		}
	}
}

func TestLoadIgnoresBufferDirOverride(t *testing.T) {
	dir := t.TempDir()
	chdir(t, dir)

	const body = `{"BufferDir": "/tmp/should-be-ignored"}`
	if err := os.WriteFile(filepath.Join(dir, DefaultConfigFile), []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}

	cfg, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	if cfg.BufferDir != DefaultBufferDir {
		t.Fatalf("BufferDir = %q, want it to stay internally determined as %q", cfg.BufferDir, DefaultBufferDir)
	}
}

func TestExpandHome(t *testing.T) {
	t.Setenv("HOME", "/home/example")
	for in, want := range map[string]string{
		"~/data":   "/home/example/data",
		"/srv/sm":  "/srv/sm",
		"relative": "relative",
		"~other":   "~other",
	} {
		if got, err := expandHome(in); err != nil || got != want {
			t.Fatalf("expandHome(%q) = %q, %v; want %q", in, got, err, want)
		}
	}
	t.Setenv("HOME", "relative-home")
	if _, err := expandHome("~/data"); err == nil {
		t.Fatal("accepted a relative home directory")
	}
}

func TestLoadRecordingStorageLimits(t *testing.T) {
	dir := t.TempDir()
	chdir(t, dir)

	for _, body := range []string{
		`{"RecordingStorageSize": 4}`,
		`{"RecordingStorageSize": 102401}`,
		`{"RecordingStorageSize": 17179869184}`,
		`{"RetentionDays": -1}`,
		`{"RetentionDays": ` + strconv.Itoa(MaxRetentionDays+1) + `}`,
		`{"CleanupSchedule": "@daily"}`,
		`{"CleanupSchedule": "@every 1h"}`,
		`{"CleanupSchedule": "TZ=UTC 0 3 * * *"}`,
		`{"CleanupSchedule": "0 0 3 * * *"}`,
		`{"CleanupSchedule": "0 0 30 2 *"}`,
		`{"CleanupSchedule": "   "}`,
		`{"CleanupSchedule": "invalid"}`,
	} {
		if err := os.WriteFile(filepath.Join(dir, DefaultConfigFile), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
		if _, err := Load(); err == nil {
			t.Fatalf("accepted %s", body)
		}
	}

	const body = `{"RecordingStorageSize": 6000, "RetentionDays": 0, "CleanupSchedule": "*/15 * * * *"}`
	if err := os.WriteFile(filepath.Join(dir, DefaultConfigFile), []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
	cfg, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	if cfg.RecordingStorageSize != 6000<<30 || cfg.RetentionDays != 0 || cfg.CleanupSchedule != "*/15 * * * *" {
		t.Fatalf("got %d bytes, %d retention days, schedule %q", cfg.RecordingStorageSize, cfg.RetentionDays, cfg.CleanupSchedule)
	}

	maxConfig := `{"RetentionDays": ` + strconv.Itoa(MaxRetentionDays) + `}`
	if err := os.WriteFile(filepath.Join(dir, DefaultConfigFile), []byte(maxConfig), 0o600); err != nil {
		t.Fatal(err)
	}
	cfg, err = Load()
	if err != nil {
		t.Fatal(err)
	}
	if cfg.RetentionDays != MaxRetentionDays || cfg.CleanupSchedule != "" {
		t.Fatalf("maximum retention: got %d days (%q), want %d days", cfg.RetentionDays, cfg.CleanupSchedule, MaxRetentionDays)
	}
}

func TestLoadWarnsWhenRetentionHasNoSchedule(t *testing.T) {
	dir := t.TempDir()
	chdir(t, dir)
	t.Setenv("SM_DATA_DIR", "")
	var output bytes.Buffer
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&output, nil)))
	t.Cleanup(func() { slog.SetDefault(previous) })

	for _, tc := range []struct {
		body     string
		wantWarn bool
	}{
		{body: `{"RetentionDays": 7}`, wantWarn: true},
		{body: `{"RetentionDays": 7, "CleanupSchedule": "0 3 * * *"}`},
		{body: `{"RetentionDays": 0}`},
	} {
		output.Reset()
		if err := os.WriteFile(filepath.Join(dir, DefaultConfigFile), []byte(tc.body), 0o600); err != nil {
			t.Fatal(err)
		}
		if _, err := Load(); err != nil {
			t.Fatal(err)
		}
		if got := strings.Contains(output.String(), "CleanupSchedule is empty"); got != tc.wantWarn {
			t.Fatalf("%s: warning logged = %t, want %t; logs: %s", tc.body, got, tc.wantWarn, output.String())
		}
	}
}

func TestShippedConfigMatchesDefaults(t *testing.T) {
	t.Setenv("HOME", t.TempDir())
	t.Setenv("SM_DATA_DIR", "")
	t.Setenv("SM_HTTP_ADDR", "")
	t.Setenv("SM_CONFIG_FILE", "")

	shippedConfig, err := filepath.Abs(filepath.Join("..", "..", DefaultConfigFile))
	if err != nil {
		t.Fatal(err)
	}

	chdir(t, t.TempDir())
	defaults, err := Load()
	if err != nil {
		t.Fatal(err)
	}

	t.Setenv("SM_CONFIG_FILE", shippedConfig)
	shipped, err := Load()
	if err != nil {
		t.Fatal(err)
	}

	// ":8080" and "0.0.0.0:8080" both listen on all interfaces.
	defaults.HTTPAddr = shipped.HTTPAddr
	if shipped != defaults {
		t.Fatalf("shipped config.json: got %+v, want defaults %+v", shipped, defaults)
	}
}
