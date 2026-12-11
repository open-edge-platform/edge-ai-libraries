#!/bin/bash

# Group-writable files and directories: dlstreamer-pipeline-server runs as its own
# user in vippet's group and writes pipeline outputs into directories vippet creates.
umask 0002

exec uvicorn api.main:app --host 0.0.0.0 --port 7860 --ws-ping-interval 10 --ws-ping-timeout 30
