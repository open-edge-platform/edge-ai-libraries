// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

package record

import (
	"slices"
	"testing"
)

func TestRecorderArgsFlushPackets(t *testing.T) {
	for _, flush := range []bool{true, false} {
		svc := &Service{flushPackets: flush}
		args := svc.recorderArgs("media.ts")
		if got := slices.Contains(args, "-flush_packets"); got != flush {
			t.Errorf("flushPackets=%v: -flush_packets present=%v", flush, got)
		}
		if last := args[len(args)-1]; last != "media.ts" {
			t.Errorf("flushPackets=%v: last argument %q, want the output file", flush, last)
		}
	}
}
