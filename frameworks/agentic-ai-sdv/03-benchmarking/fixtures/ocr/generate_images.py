#!/usr/bin/env python3

# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: MIT

"""Generate full-page OCR fixture PNGs under fixtures/ocr/images/."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "fixtures" / "ocr" / "images"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

# ~US Letter at 150 DPI (good balance for Tesseract + file size)
PAGE_W, PAGE_H = 1275, 1650
MARGIN = 60
BODY_SIZE = 15
TITLE_SIZE = 20
LINE_SP = 20
PARA_GAP = 12

# Extra sentences cycled until each page reaches TARGET_WORDS (printed-letter density).
TARGET_WORDS = 550
_FILLER = (
    "Reviewers initial each correction in the margin when amending printed totals. "
    "Distribution lists include operations, finance, compliance, and regional safety officers. "
    "Archived scans must remain legible at three hundred dots per inch when reprocessed. "
    "Cross-reference appendix identifiers before closing the audit period. "
    "Teams note ambient humidity because paper curl affects feeder reliability on copiers. "
    "Contractors follow badge protocols and escorted access rules after eighteen hundred hours. "
    "Calibration stickers on cameras expire twelve months from the stamped service date. "
    "Shipment manifests attach when overnight carriers handle high-value media kits. "
    "Supervisors record break times so coverage stays continuous at receiving docks. "
    "Training credits apply when staff complete the annual document handling module. "
)


def _pad_body(body: str, target: int = TARGET_WORDS) -> str:
    words = body.split()
    filler = _FILLER.split()
    i = 0
    while len(words) < target:
        words.append(filler[i % len(filler)])
        i += 1
    return " ".join(words)

# One full page of body text each (padded to ~520 words).
PAGES = [
    (
        "scan_01.png",
        "Quarterly Operations Memo — OCR Fixture A",
        """
This memorandum summarizes warehouse throughput for the northern distribution hub during
the second quarter. Receiving teams logged four hundred twelve pallet movements per week on
average, with peak activity on Tuesdays and Thursdays when retail replenishment cycles align.
Inventory accuracy improved after barcode audits at dock doors; the variance between physical
count and ledger entries fell from one point eight percent to zero point six percent.

Supervisors noted that cold-chain shipments required additional verification steps. Each
temperature-controlled container now carries a dual sensor tag, and drivers confirm seal
integrity before departure. Training sessions emphasized documentation discipline because
missing signatures delayed three interstate transfers in April. Corrective actions included
a checklist laminated inside every refrigerated trailer.

Facilities maintenance completed roof repairs over aisle seven, eliminating intermittent
leaks that had damaged outer cartons of paper goods. The maintenance backlog for conveyor
belts was reduced by scheduling fifteen-minute inspections at shift change. Spare rollers
and bearings are stocked locally so replacements rarely wait on overnight freight.

Finance allocated budget for handheld scanners compatible with the upgraded inventory
platform. Pilots in June showed a twelve percent reduction in mis-picks when pickers received
haptic feedback for wrong bin confirmations. Employee safety metrics remained stable; there
were no lost-time incidents tied to material handling equipment during the quarter.

Leadership requests that all site managers submit July forecasts by the fifteenth. Forecasts
should separate seasonal promotional volume from baseline demand. Attach supporting notes
when assumptions depend on new product launches or vendor lead-time changes. Questions may
be directed to the regional planning desk during business hours.
""",
    ),
    (
        "scan_02.png",
        "Service Agreement Summary — OCR Fixture B",
        """
The parties enter this summary to describe support obligations for edge inference appliances
deployed at customer premises. Standard coverage includes firmware updates, remote health
monitoring, and replacement of failed solid-state storage modules under normal wear. Coverage
begins on the installation date and renews annually unless either party provides sixty days
written notice prior to renewal.

Response time targets differentiate severity levels. Critical failures affecting production
inference must receive engineer engagement within four hours. Major degradations that allow
continued operation with reduced throughput require acknowledgment within one business day.
Minor issues such as cosmetic enclosure damage or non-blocking telemetry gaps are scheduled
into the next maintenance window at mutual convenience.

Customers maintain environmental conditions within published limits for ambient temperature,
relative humidity, and input voltage stability. Surge protection and grounded outlets are
required for all installations. Customer personnel grant secure remote access through an
approved jump host when ticket resolution depends on log collection or controlled restarts.

Software licenses for bundled models remain valid for the contract term and permit on-device
inference only. Export, re-hosting, or fine-tuning outside approved workflows requires a
separate license rider. Audit rights allow the provider to verify compliance once per year
with reasonable notice and minimal disruption to operations.

Either party may terminate for material breach if uncured thirty days after written notice.
Upon termination, customer data retained on appliances must be wiped using documented secure
erase procedures, and a certificate of destruction will be supplied upon request. Transition
assistance for migrating workloads may be purchased under time-and-materials rates listed in
the fee schedule appendix.
""",
    ),
    (
        "scan_03.png",
        "Technical Field Report — OCR Fixture C",
        """
Technician record for on-site validation of optical character recognition pipelines used in
document intake workflows. The inspection verified camera focus, lighting uniformity, and
deskew parameters on a sample batch of mixed invoices and delivery receipts. Baseline captures
used eight megapixel grayscale mode with fixed exposure to reduce motion blur on hand-fed
pages.

Tesseract version five point three was invoked with page segmentation mode tuned for uniform
blocks of text. Preprocessing applied adaptive thresholding and despeckle filters when scans
showed salt noise from low toner cartridges. For photographs of crumpled receipts, mild
Gaussian blur preceded thresholding to suppress high-frequency paper texture without smearing
strokes.

Character error rates were estimated by comparing recognized strings to manually keyed ground
truth for fifty pages. Uncorrected error rate averaged two point one percent on laser prints
and four point seven percent on mobile photos taken under fluorescent lighting. Numerals in
currency amounts were more reliable than heavily kerned serif headers on promotional flyers.

Recommendations include enforcing minimum three hundred dots per inch effective resolution,
rejecting captures with clipped margins, and prompting operators to retake images when glare
covers more than ten percent of the field. Batch jobs should log confidence scores when the
engine exposes them so downstream rules can route low-confidence pages to human review.

Appendix tables list serial numbers for tested devices, firmware hashes, and checksums of
golden image sets stored on the engineering file share. Repeat this field report after any
camera module swap or major library upgrade to preserve traceability for compliance audits.
""",
    ),
    (
        "scan_04.png",
        "Employee Handbook Excerpt — OCR Fixture D",
        """
Welcome to the team. This excerpt outlines conduct expectations, workplace safety, and use
of information systems. Every employee receives training during onboarding and must acknowledge
these policies annually through the human resources portal. Managers are responsible for
 reinforcing standards during team meetings and for escalating concerns promptly.

Professional behavior includes respectful communication, punctual attendance, and accurate
time reporting. Harassment, discrimination, and retaliation are prohibited. Report incidents
to human resources or the ethics hotline; retaliation against good-faith reporters is treated
as a serious violation subject to disciplinary action up to and including termination.

Workplace safety requires wearing required personal protective equipment in marked areas,
keeping aisles clear, and following lockout procedures before servicing powered equipment.
Report near misses so preventive measures can be implemented before injuries occur. Emergency
exits must remain unobstructed at all times; participate in scheduled fire drills.

Information systems are provided for business purposes. Credentials are individual and must
not be shared. Multi-factor authentication is mandatory for remote access. Do not install
unapproved software on company devices. Sensitive customer data must be stored only on
encrypted drives and transmitted through approved channels with logging enabled.

Travel and expense reimbursement follows the published spending limits and receipt rules.
Submit expenses within thirty days of incurring them. Original receipts are required for
amounts above the threshold defined in the finance policy. Personal expenses are never
reimbursable. Questions about policy interpretation should be directed to your supervisor
or the payroll office before committing to non-standard arrangements.
""",
    ),
    (
        "scan_05.png",
        "Inventory Audit Worksheet — OCR Fixture E",
        """
Physical inventory count sheet for café and grocery simulation stockrooms. Count teams work
in pairs: one person reads bin labels aloud while the second records quantities on this form.
Do not erase entries; strike through mistakes with a single line and initial the correction.

Section one lists dry goods stored at ambient temperature. Verify unit of measure before
recording; some SKUs are tracked by case while others are tracked by each. Convert cases to
eaches only when the master item record specifies a pack size. Note damaged cartons in the
comments column and set aside product for quality review rather than adjusting counts silently.

Section two covers refrigerated dairy and prepared foods. Check use-by dates during counting.
Expired items should be quarantined and counted separately under code EXPIRED so finance can
 reconcile shrink. Temperature logs for the walk-in cooler must be attached when counts occur
 outside standard business hours or after a power event.

Section three documents packaging and consumables such as cups, lids, napkins, and cleaning
supplies. These items often share visually similar bins; confirm SKU barcodes with a scanner
when available. High-variance items from prior audits—espresso beans, oat milk, and paper
cups—require a second independent recount before signing the worksheet.

After counts, supervisors compare totals to system on-hand quantities and investigate variances
 exceeding two percent of extended cost. Document root causes such as receiving errors, unposted
 transfers, or unrecorded waste. Scan completed worksheets to the document archive within
 twenty-four hours so optical recognition benchmarks and accounts payable workflows reference
 identical numeric values.
""",
    ),
]


def _font(size: int, bold: bool = False):
    path = FONT_B if bold else FONT
    return ImageFont.truetype(path, size=size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current: list[str] = []
    for word in words:
        trial = " ".join(current + [word]) if current else word
        if draw.textlength(trial, font=font) <= max_width:
            current.append(word)
        else:
            if current:
                lines.append(" ".join(current))
            current = [word]
    if current:
        lines.append(" ".join(current))
    return lines


def _draw_page(filename: str, title: str, body: str) -> None:
    body = _pad_body(body)
    body = " ".join(body.split())
    img = Image.new("RGB", (PAGE_W, PAGE_H), color=(252, 251, 247))
    draw = ImageDraw.Draw(img)
    title_font = _font(TITLE_SIZE, bold=True)
    body_font = _font(BODY_SIZE)
    max_w = int(PAGE_W * 0.52)
    y = MARGIN

    draw.text((MARGIN, y), title, fill=(15, 15, 15), font=title_font)
    y += TITLE_SIZE + PARA_GAP + 6

    lines_drawn = 0
    for line in _wrap(draw, body, body_font, max_w):
        if y > PAGE_H - MARGIN - LINE_SP:
            break
        draw.text((MARGIN, y), line, fill=(25, 25, 25), font=body_font)
        y += LINE_SP
        lines_drawn += 1

    path = OUT / filename
    img.save(path, format="PNG", optimize=True)
    print(
        f"wrote {path} ({PAGE_W}x{PAGE_H}, {len(body.split())} words, "
        f"{lines_drawn} lines)"
    )


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for filename, title, body in PAGES:
        _draw_page(filename, title, body)
    print(f"Done: {len(PAGES)} full-page images in {OUT}")


if __name__ == "__main__":
    main()
