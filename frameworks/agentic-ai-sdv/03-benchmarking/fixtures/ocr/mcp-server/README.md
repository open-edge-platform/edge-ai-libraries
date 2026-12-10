# Placeholder OCR MCP server for Hermes config.

Hermes must expose an `ocr_batch` (or equivalent) tool for the **ocr_batch** scenario.
Point `~/.hermes/config.yaml` at a server under this directory when you implement it
(e.g. Python + Tesseract with `OCR_THREADS` from the agent prompt / MCP env).

Images for the benchmark live in `../images/`.
