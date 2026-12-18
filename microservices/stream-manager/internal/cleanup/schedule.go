// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

package cleanup

import (
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/adhocore/gronx"
)

// Schedule represents a validated 5-field UTC CRON schedule.
type Schedule struct {
	expr string
}

// ParseSchedule parses a standard 5-field CRON expression evaluated in UTC.
func ParseSchedule(expr string) (Schedule, error) {
	if strings.ContainsAny(expr, "@=") {
		return Schedule{}, errors.New("schedule must be a standard 5-field CRON expression")
	}
	fields := strings.Fields(expr)
	if len(fields) != 5 {
		return Schedule{}, errors.New("schedule must have exactly 5 fields")
	}
	normalized := strings.Join(fields, " ")
	if !gronx.IsValid(normalized) {
		return Schedule{}, fmt.Errorf("invalid CRON expression %q", expr)
	}
	for i, field := range fields {
		for token := range strings.SplitSeq(field, ",") {
			if token == "" {
				return Schedule{}, fmt.Errorf("invalid CRON expression %q", expr)
			}
			probe := []string{"*", "*", "*", "*", "*"}
			probe[i] = token
			if !gronx.IsValid(strings.Join(probe, " ")) {
				return Schedule{}, fmt.Errorf("invalid CRON expression %q", expr)
			}
		}
	}
	if _, err := gronx.NextTickAfter(normalized, time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC), false); err != nil {
		return Schedule{}, fmt.Errorf("schedule %q never triggers: %w", expr, err)
	}
	return Schedule{expr: normalized}, nil
}

// Next returns the next scheduled instant strictly after the given time in UTC.
func (s Schedule) Next(after time.Time) (time.Time, error) {
	next, err := gronx.NextTickAfter(s.expr, after.UTC(), false)
	if err != nil {
		return time.Time{}, fmt.Errorf("next run of schedule %q: %w", s.expr, err)
	}
	return next.UTC(), nil
}
