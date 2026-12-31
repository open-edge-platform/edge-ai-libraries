# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import tempfile
import unittest
from unittest.mock import patch

import rag_store
from rag_store import RagDocumentError, RagStore


def _pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R"
        b"/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length %d>>stream\n" % len(stream) + stream + b"\nendstream",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    body = b"%PDF-1.4\n"
    offsets = []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(body))
        body += b"%d 0 obj\n" % number + obj + b"\nendobj\n"
    xref = len(body)
    body += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    body += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    body += b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return body


class SplitTextTests(unittest.TestCase):
    def test_short_text_is_one_chunk(self) -> None:
        self.assertEqual(rag_store.split_text("  a  b\n\nc "), ["a b\nc"])

    def test_long_text_overlaps_and_respects_size(self) -> None:
        words = [f"word{i:04d}" for i in range(1000)]
        chunks = rag_store.split_text(" ".join(words))

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= rag_store.CHUNK_SIZE for chunk in chunks))
        for previous, current in zip(chunks, chunks[1:]):
            self.assertIn(current.split()[0], previous.split())
        self.assertEqual(chunks[-1].split()[-1], words[-1])

    def test_empty_text_has_no_chunks(self) -> None:
        self.assertEqual(rag_store.split_text(" \n "), [])


class ExtractPdfTests(unittest.TestCase):
    def test_layout_text_joins_table_cells(self) -> None:
        self.assertEqual(
            rag_store._layout_text(
                "   Smoky Firewall    Quarter-pound patty,     $8.29     710\n"
                "                     jalapenos.\n\n"
            ),
            "Smoky Firewall | Quarter-pound patty, | $8.29 | 710\njalapenos.",
        )

    def test_extracts_page_text(self) -> None:
        pages = rag_store.extract_pdf_pages(_pdf("Edge AI runs on OpenVINO"))

        self.assertEqual(len(pages), 1)
        self.assertIn("Edge AI runs on OpenVINO", pages[0])
        self.assertEqual(rag_store.chunk_pages(pages)[0][0], 1)

    def test_rejects_non_pdf(self) -> None:
        with self.assertRaises(RagDocumentError):
            rag_store.extract_pdf_pages(b"%PDF-1.4 not really a pdf")


class RagStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        patcher = patch.object(rag_store, "RAG_DATA_DIR", temp_dir.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        RagStore._instance = None
        self.addCleanup(setattr, RagStore, "_instance", None)

    def test_add_search_persist_and_delete(self) -> None:
        store = RagStore()
        document = store.add_document(
            "guide.pdf",
            2,
            [(1, "about cats"), (2, "about GPUs")],
            [[1.0, 0.0], [0.0, 2.0]],
            "emb",
            b"%PDF-guide",
        )
        store.add_document(
            "other.pdf", 1, [(1, "x")], [[0.0, 1.0]], "other-emb", b"%PDF"
        )

        hits = store.search([0.1, 1.0], "emb", top_k=1)
        self.assertEqual(
            [(h.chunk.text, h.chunk.page) for h in hits], [("about GPUs", 2)]
        )
        self.assertAlmostEqual(hits[0].score, 0.995, places=3)
        self.assertEqual(store.count_chunks("emb"), 2)

        RagStore._instance = None
        reloaded = RagStore()
        self.assertEqual(
            [d.filename for d in reloaded.list_documents()], ["guide.pdf", "other.pdf"]
        )
        self.assertEqual(len(reloaded.search([1.0, 0.0], "emb", top_k=5)), 2)

        found = reloaded.document_file(document.id)
        assert found is not None
        with open(found[1], "rb") as f:
            self.assertEqual(f.read(), b"%PDF-guide")
        self.assertIsNone(reloaded.document_file("../../etc"))

        self.assertTrue(reloaded.delete_document(document.id))
        self.assertFalse(reloaded.delete_document(document.id))
        self.assertFalse(reloaded.delete_document("../../etc"))
        self.assertEqual(reloaded.search([1.0, 0.0], "emb", top_k=5), [])

    def test_rejects_mismatched_vectors(self) -> None:
        with self.assertRaises(RagDocumentError):
            RagStore().add_document("a.pdf", 1, [(1, "a")], [], "emb", b"%PDF")


if __name__ == "__main__":
    unittest.main()
