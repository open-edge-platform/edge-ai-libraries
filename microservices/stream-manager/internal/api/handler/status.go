// SPDX-FileCopyrightText: Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

package handler

import (
	"net/http"

	"github.com/gin-gonic/gin"

	"github.com/open-edge-platform/edge-ai-libraries/microservices/stream-manager/internal/cleanup"
)

// CleanupStatusProvider reports the current scheduled cleanup status.
type CleanupStatusProvider interface {
	Status() cleanup.Status
}

type statusResponse struct {
	Status      string         `json:"status"`
	Version     string         `json:"version"`
	BuildNumber string         `json:"build_number"`
	BuildDate   string         `json:"build_date"`
	Cleanup     cleanup.Status `json:"cleanup"`
}

// StatusHandler serves the Service status API with build details supplied by main.
type StatusHandler struct {
	Version     string
	BuildNumber string
	BuildDate   string
	Cleanup     CleanupStatusProvider
}

// Status handles GET /status.
func (h StatusHandler) Status(c *gin.Context) {
	var cleanupStatus cleanup.Status
	if h.Cleanup != nil {
		cleanupStatus = h.Cleanup.Status()
	}
	c.JSON(http.StatusOK, statusResponse{
		Status:      "ok",
		Version:     h.Version,
		BuildNumber: h.BuildNumber,
		BuildDate:   h.BuildDate,
		Cleanup:     cleanupStatus,
	})
}
