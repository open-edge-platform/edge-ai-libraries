/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * EventSource (SSE) client for a run's output. A dropped connection resumes from the last line received.
 */
'use strict';

const StreamService = (function () {
  const RETRY_MS = 1000;
  const MAX_FAILURES = 5;

  // A restarted server no longer knows the run, so after MAX_FAILURES silent retries onLost fires and the stream stops.
  function openRun(id, from, handlers) {
    let count = from;
    let failures = 0;
    let closed = false;
    let source = null;
    let timer = null;

    function connect() {
      source = new EventSource(`/api/runs/${id}/events?from=${count}`);
      source.onmessage = (event) => {
        count += 1;
        failures = 0;
        handlers.onLine(JSON.parse(event.data));
      };
      source.addEventListener('done', (event) => {
        closed = true;
        source.close();
        handlers.onDone(JSON.parse(event.data));
      });
      source.onerror = () => {
        source.close();
        if (closed) return;
        if (failures >= MAX_FAILURES) {
          closed = true;
          handlers.onLost();
          return;
        }
        failures += 1;
        timer = setTimeout(connect, RETRY_MS);
      };
    }

    connect();
    return {
      close() {
        closed = true;
        clearTimeout(timer);
        if (source) source.close();
      },
    };
  }

  return { openRun };
})();
