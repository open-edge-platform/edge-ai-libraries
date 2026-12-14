# OCR benchmark images

Five **full-page** synthetic scan PNGs (**1275×1650 px**, **~550 words**, **~48–50 lines** of body text each) for Tesseract and agent OCR scenarios.

| File | Title on page |
|------|----------------|
| `scan_01.png` | Quarterly Operations Memo |
| `scan_02.png` | Service Agreement Summary |
| `scan_03.png` | Technical Field Report (OCR/Tesseract) |
| `scan_04.png` | Employee Handbook Excerpt |
| `scan_05.png` | Inventory Audit Worksheet |

Regenerate:

```bash
python3 fixtures/ocr/generate_images.py
```

## Manual Tesseract

```bash
cd /path/to/frameworks.ai.agentic-ai-sdv/03-benchmarking
for f in fixtures/ocr/images/scan_*.png; do
  echo "=== $f ==="
  tesseract "$f" stdout 2>/dev/null | head -40
  echo "..."
done
```

Full paths:

```
/path/to/frameworks.ai.agentic-ai-sdv/03-benchmarking/fixtures/ocr/images/scan_01.png
/path/to/frameworks.ai.agentic-ai-sdv/03-benchmarking/fixtures/ocr/images/scan_02.png
/path/to/frameworks.ai.agentic-ai-sdv/03-benchmarking/fixtures/ocr/images/scan_03.png
/path/to/frameworks.ai.agentic-ai-sdv/03-benchmarking/fixtures/ocr/images/scan_04.png
/path/to/frameworks.ai.agentic-ai-sdv/03-benchmarking/fixtures/ocr/images/scan_05.png
```

Directory for bulk OCR:

```
/path/to/frameworks.ai.agentic-ai-sdv/03-benchmarking/fixtures/ocr/images/
```
