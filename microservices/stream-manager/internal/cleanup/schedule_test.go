// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

package cleanup

import (
	"testing"
	"time"
)

func TestParseScheduleAndNext(t *testing.T) {
	ist := time.FixedZone("IST", 5*3600+30*60)
	est := time.FixedZone("EST", -5*3600)

	cases := []struct {
		name  string
		expr  string
		after time.Time
		want  time.Time
		ok    bool
	}{
		// Valid expressions
		{
			name:  "every minute",
			expr:  "* * * * *",
			after: time.Date(2026, 5, 10, 12, 0, 0, 0, time.UTC),
			want:  time.Date(2026, 5, 10, 12, 1, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "every minute sub-second after",
			expr:  "* * * * *",
			after: time.Date(2026, 5, 10, 12, 0, 0, 500, time.UTC),
			want:  time.Date(2026, 5, 10, 12, 1, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "daily 03:00 before boundary",
			expr:  "0 3 * * *",
			after: time.Date(2026, 5, 10, 2, 59, 59, 999999999, time.UTC),
			want:  time.Date(2026, 5, 10, 3, 0, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "daily 03:00 exact boundary",
			expr:  "0 3 * * *",
			after: time.Date(2026, 5, 10, 3, 0, 0, 0, time.UTC),
			want:  time.Date(2026, 5, 11, 3, 0, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "daily 03:00 sub-second past boundary",
			expr:  "0 3 * * *",
			after: time.Date(2026, 5, 10, 3, 0, 0, 500000000, time.UTC),
			want:  time.Date(2026, 5, 11, 3, 0, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "step minutes",
			expr:  "*/15 * * * *",
			after: time.Date(2026, 5, 10, 10, 15, 0, 0, time.UTC),
			want:  time.Date(2026, 5, 10, 10, 30, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "step hours",
			expr:  "0 */6 * * *",
			after: time.Date(2026, 5, 10, 6, 0, 0, 0, time.UTC),
			want:  time.Date(2026, 5, 10, 12, 0, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "weekday range",
			expr:  "0 9-17 * * 1-5",
			after: time.Date(2026, 5, 8, 17, 0, 0, 0, time.UTC), // Friday
			want:  time.Date(2026, 5, 11, 9, 0, 0, 0, time.UTC), // Monday
			ok:    true,
		},
		{
			name:  "lists",
			expr:  "0,30 2,14 * * *",
			after: time.Date(2026, 5, 10, 2, 30, 0, 0, time.UTC),
			want:  time.Date(2026, 5, 10, 14, 0, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "sunday 0",
			expr:  "0 2 * * 0",
			after: time.Date(2026, 5, 9, 2, 0, 0, 0, time.UTC), // Saturday
			want:  time.Date(2026, 5, 10, 2, 0, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "sunday 7",
			expr:  "0 2 * * 7",
			after: time.Date(2026, 5, 9, 2, 0, 0, 0, time.UTC), // Saturday
			want:  time.Date(2026, 5, 10, 2, 0, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "sunday name",
			expr:  "0 2 * * SUN",
			after: time.Date(2026, 5, 9, 2, 0, 0, 0, time.UTC),
			want:  time.Date(2026, 5, 10, 2, 0, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "month and weekday names",
			expr:  "0 0 * JAN-DEC MON-FRI",
			after: time.Date(2026, 5, 10, 0, 0, 0, 0, time.UTC), // Sunday
			want:  time.Date(2026, 5, 11, 0, 0, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "lowercase names and extra spaces",
			expr:  "  15   4   *   jan   mon  ",
			after: time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC),
			want:  time.Date(2026, 1, 5, 4, 15, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "leap day",
			expr:  "0 0 29 2 *",
			after: time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC),
			want:  time.Date(2028, 2, 29, 0, 0, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "month rollover",
			expr:  "0 0 1 * *",
			after: time.Date(2026, 1, 31, 23, 59, 0, 0, time.UTC),
			want:  time.Date(2026, 2, 1, 0, 0, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "year rollover",
			expr:  "59 23 31 12 *",
			after: time.Date(2026, 12, 31, 23, 59, 0, 0, time.UTC),
			want:  time.Date(2027, 12, 31, 23, 59, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "UTC conversion from positive offset",
			expr:  "0 3 * * *",
			after: time.Date(2026, 5, 10, 8, 0, 0, 0, ist), // 02:30 UTC
			want:  time.Date(2026, 5, 10, 3, 0, 0, 0, time.UTC),
			ok:    true,
		},
		{
			name:  "UTC conversion from negative offset",
			expr:  "0 3 * * *",
			after: time.Date(2026, 5, 9, 22, 30, 0, 0, est), // 2026-05-10 03:30 UTC
			want:  time.Date(2026, 5, 11, 3, 0, 0, 0, time.UTC),
			ok:    true,
		},

		// Invalid expressions
		{name: "empty", expr: ""},
		{name: "whitespace", expr: "   \t  "},
		{name: "macro daily", expr: "@daily"},
		{name: "macro hourly", expr: "@hourly"},
		{name: "macro every", expr: "@every 5m"},
		{name: "tz prefix", expr: "TZ=UTC 0 3 * * *"},
		{name: "cron tz prefix", expr: "CRON_TZ=America/New_York 0 3 * * *"},
		{name: "4 fields", expr: "0 3 * *"},
		{name: "6 fields", expr: "0 0 3 * * *"},
		{name: "7 fields", expr: "0 0 3 * * * 2026"},
		{name: "minute out of range", expr: "60 * * * *"},
		{name: "hour out of range", expr: "0 24 * * *"},
		{name: "day 0", expr: "0 0 0 * *"},
		{name: "day 32", expr: "0 0 32 * *"},
		{name: "month 0", expr: "0 0 * 0 *"},
		{name: "month 13", expr: "0 0 * 13 *"},
		{name: "weekday 8", expr: "0 0 * * 8"},
		{name: "list wildcard then invalid", expr: "*,99 * * * *"},
		{name: "list zero then invalid", expr: "0,60 * * * *"},
		{name: "trailing comma", expr: "0, * * * *"},
		{name: "empty list element", expr: "1,,2 * * * *"},
		{name: "zero step", expr: "*/0 * * * *"},
		{name: "reversed range", expr: "5-2 * * * *"},
		{name: "impossible feb 30", expr: "0 0 30 2 *"},
		{name: "impossible apr 31", expr: "0 0 31 4 *"},
		{name: "impossible jun 31", expr: "0 0 31 6 *"},
		{name: "impossible sep 31", expr: "0 0 31 9 *"},
		{name: "impossible nov 31", expr: "0 0 31 11 *"},
		{name: "garbage", expr: "not a cron expr"},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			sched, err := ParseSchedule(tc.expr)
			if tc.ok {
				if err != nil {
					t.Fatalf("ParseSchedule(%q) unexpected error: %v", tc.expr, err)
				}
				got, err := sched.Next(tc.after)
				if err != nil {
					t.Fatalf("Next(%v) unexpected error: %v", tc.after, err)
				}
				if got.Location() != time.UTC {
					t.Fatalf("Next(%v) location = %v, want UTC", tc.after, got.Location())
				}
				if !got.Equal(tc.want) {
					t.Fatalf("Next(%v) = %v, want %v", tc.after, got, tc.want)
				}
			} else if err == nil {
				t.Fatalf("ParseSchedule(%q) expected error, got nil", tc.expr)
			}
		})
	}
}

func TestScheduleNextReportsUnreachableRun(t *testing.T) {
	after := time.Date(2026, 5, 10, 12, 0, 0, 0, time.UTC)
	for _, sched := range []Schedule{{}, {expr: "0 0 30 2 *"}} {
		if next, err := sched.Next(after); err == nil {
			t.Fatalf("Next(%q) = %v, want error", sched.expr, next)
		}
	}
}
