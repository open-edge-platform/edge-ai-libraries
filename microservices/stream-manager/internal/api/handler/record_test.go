// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

package handler

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"

	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/record"
	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/storage"
)

func TestRecordErrors(t *testing.T) {
	gin.SetMode(gin.TestMode)
	cases := []struct {
		err    error
		status int
		code   string
	}{
		{storage.ErrStorageFull, http.StatusInsufficientStorage, "storage_full"},
		{record.ErrCapacity, http.StatusTooManyRequests, "capacity_exhausted"},
		{record.ErrConflict, http.StatusConflict, "record_not_ready"},
		{record.ErrCleanup, http.StatusServiceUnavailable, "storage_unavailable"},
	}
	for _, tc := range cases {
		rec := httptest.NewRecorder()
		c, _ := gin.CreateTestContext(rec)
		writeRecordError(c, tc.err)
		if rec.Code != tc.status || errorCode(t, rec) != tc.code {
			t.Fatalf("%v: got %d %s, want %d %s", tc.err, rec.Code, rec.Body, tc.status, tc.code)
		}
	}
}

func TestStorageFullDetailGivesNextSteps(t *testing.T) {
	gin.SetMode(gin.TestMode)
	for name, write := range map[string]func(*gin.Context){
		"record":   func(c *gin.Context) { writeRecordError(c, storage.ErrStorageFull) },
		"retrieve": func(c *gin.Context) { writeRetrieveError(c, storage.ErrStorageFull, false) },
	} {
		rec := httptest.NewRecorder()
		c, _ := gin.CreateTestContext(rec)
		write(c)
		var body struct {
			Detail string `json:"error_detail"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
			t.Fatal(err)
		}
		if rec.Code != http.StatusInsufficientStorage || !strings.Contains(body.Detail, "delete recordings") ||
			!strings.Contains(body.Detail, "Recording Cleanup") {
			t.Fatalf("%s: got %d %q, want 507 with next steps", name, rec.Code, body.Detail)
		}
	}
}
