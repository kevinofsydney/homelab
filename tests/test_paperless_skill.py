"""Tests for the Hermes /paperless helper script and n8n workflow templates."""
import http.server
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLIENT_PATH = ROOT / "config/hermes/skills/paperless/scripts/paperless-client.py"
WORKFLOW_DIR = ROOT / "compose/n8n/workflows"

spec = importlib.util.spec_from_file_location("paperless_client", CLIENT_PATH)
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)


class _StubHandler(http.server.BaseHTTPRequestHandler):
    expected_secret = "0123456789abcdef0123456789abcdef"
    fail_mode = None
    last_request = None

    def log_message(self, fmt, *args):
        return

    def _check_auth(self):
        if self.headers.get(client.SECRET_HEADER) != self.expected_secret:
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'{"ok":false,"error":"unauthorized"}')
            return False
        return True

    def do_GET(self):
        if self.fail_mode == "echo_secret":
            self.send_response(500)
            self.end_headers()
            self.wfile.write(f"boom {self.expected_secret}".encode())
            return
        if not self._check_auth():
            return
        if self.path == "/webhook/paperless-taxonomy":
            body = json.dumps(
                {
                    "tags": ["receipt", "warranty"],
                    "correspondents": ["Example Store"],
                    "document_types": ["Invoice", "Receipt"],
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        type(self).last_request = {
            "path": self.path,
            "content_type": self.headers.get("Content-Type", ""),
            "body": raw,
        }
        if not self._check_auth():
            return
        if self.fail_mode == "reject_json":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":false,"error":"duplicate"}')
            return
        if self.fail_mode == "http_502":
            self.send_response(502)
            self.end_headers()
            self.wfile.write(f"upstream error {self.expected_secret}".encode())
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(
            json.dumps(
                {
                    "ok": True,
                    "task_id": "11111111-2222-3333-4444-555555555555",
                    "applied": {"title": "Test Receipt", "tags": ["receipt", "new-tag"]},
                    "created": {"correspondent": "New Vendor", "tags": ["new-tag"]},
                }
            ).encode()
        )


class PaperlessClientTests(unittest.TestCase):
    def setUp(self):
        _StubHandler.fail_mode = None
        _StubHandler.last_request = None
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.port}/webhook"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_find_latest_cached_filters_and_sorts(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            images = cache / "images"
            docs = cache / "documents"
            images.mkdir()
            docs.mkdir()

            older = images / "img_old.jpg"
            newer = images / "img_new.jpg"
            pdf = docs / "doc_1_invoice.pdf"
            ignored = docs / "notes.txt"
            for p, content in [(older, b"jpg1"), (newer, b"jpg2"), (pdf, b"%PDF"), (ignored, b"txt")]:
                p.write_bytes(content)

            os.utime(older, (1000, 1000))
            os.utime(newer, None)
            os.utime(pdf, None)

            all_items = client.find_latest_cached(kind="any", limit=5, max_age_minutes=60, cache_root=cache)
            names = [item["name"] for item in all_items]
            self.assertIn("img_new.jpg", names)
            self.assertIn("doc_1_invoice.pdf", names)
            self.assertNotIn("img_old.jpg", names)
            self.assertNotIn("notes.txt", names)

            img_only = client.find_latest_cached(kind="image", limit=5, max_age_minutes=0, cache_root=cache)
            self.assertEqual([item["name"] for item in img_only], ["img_new.jpg", "img_old.jpg"])

    def test_taxonomy_and_secret_redaction(self):
        data = client.fetch_taxonomy(self.base_url, _StubHandler.expected_secret)
        self.assertEqual(data["tags"], ["receipt", "warranty"])

        _StubHandler.fail_mode = "echo_secret"
        with self.assertRaises(RuntimeError) as ctx:
            client.fetch_taxonomy(self.base_url, _StubHandler.expected_secret)
        self.assertNotIn(_StubHandler.expected_secret, str(ctx.exception))
        self.assertIn("[REDACTED]", str(ctx.exception))

    def test_upload_multipart_and_safe_cache_deletion(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache"
            (cache / "images").mkdir(parents=True)
            photo = cache / "images" / "img_test.jpg"
            photo.write_bytes(b"\xff\xd8\xff\xe0test-jpeg")

            result = client.upload_document(
                base_url=self.base_url,
                secret=_StubHandler.expected_secret,
                file_path=photo,
                title="Test Receipt",
                created="2026-12-14",
                correspondent="New Vendor",
                document_type="Receipt",
                tags=["receipt", "New-Tag", "receipt"],
                delete_after=True,
                cache_root=cache,
            )
            self.assertTrue(result["ok"])
            self.assertTrue(result["local_cache_deleted"])
            self.assertFalse(photo.exists())

            req = _StubHandler.last_request
            self.assertEqual(req["path"], "/webhook/paperless-upload")
            self.assertTrue(req["content_type"].startswith("multipart/form-data; boundary="))
            self.assertIn(b'name="title"\r\n\r\nTest Receipt\r\n', req["body"])
            self.assertIn(b'name="created"\r\n\r\n2026-12-14\r\n', req["body"])
            self.assertIn(b'name="correspondent"\r\n\r\nNew Vendor\r\n', req["body"])
            self.assertIn(b'name="document_type"\r\n\r\nReceipt\r\n', req["body"])
            self.assertIn(b'name="tags"\r\n\r\n["receipt", "New-Tag"]\r\n', req["body"])
            self.assertIn(b'filename="img_test.jpg"', req["body"])
            self.assertIn(b"\xff\xd8\xff\xe0test-jpeg", req["body"])

    def test_upload_never_deletes_outside_cache_or_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache"
            (cache / "images").mkdir(parents=True)
            outside = Path(tmp) / "outside.pdf"
            outside.write_bytes(b"%PDF-1.4 sample")

            res = client.upload_document(
                base_url=self.base_url,
                secret=_StubHandler.expected_secret,
                file_path=outside,
                title="Outside File",
                delete_after=True,
                cache_root=cache,
            )
            self.assertFalse(res["local_cache_deleted"])
            self.assertTrue(outside.exists())

            cached_pdf = cache / "images" / "img_keep.jpg"
            cached_pdf.write_bytes(b"\xff\xd8\xff")
            _StubHandler.fail_mode = "http_502"
            with self.assertRaises(RuntimeError) as ctx:
                client.upload_document(
                    base_url=self.base_url,
                    secret=_StubHandler.expected_secret,
                    file_path=cached_pdf,
                    title="Fail Test",
                    delete_after=True,
                    cache_root=cache,
                )
            self.assertNotIn(_StubHandler.expected_secret, str(ctx.exception))
            self.assertTrue(cached_pdf.exists())

            _StubHandler.fail_mode = "reject_json"
            with self.assertRaises(RuntimeError):
                client.upload_document(
                    base_url=self.base_url,
                    secret=_StubHandler.expected_secret,
                    file_path=cached_pdf,
                    title="Reject Test",
                    delete_after=True,
                    cache_root=cache,
                )
            self.assertTrue(cached_pdf.exists())

    def test_upload_validation_rejects_bad_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_ext = Path(tmp) / "script.sh"
            bad_ext.write_text("#!/bin/sh\n")
            with self.assertRaises(ValueError):
                client.upload_document(
                    base_url=self.base_url,
                    secret=_StubHandler.expected_secret,
                    file_path=bad_ext,
                    title="Bad Ext",
                )

            good_pdf = Path(tmp) / "ok.pdf"
            good_pdf.write_bytes(b"%PDF-1.4")
            with self.assertRaises(ValueError):
                client.upload_document(
                    base_url=self.base_url,
                    secret=_StubHandler.expected_secret,
                    file_path=good_pdf,
                    title="Bad Date",
                    created="14-12-2026",
                )


class N8nWorkflowTemplateTests(unittest.TestCase):
    BANNED_NODES = {
        "n8n-nodes-base.executeCommand",
        "n8n-nodes-base.ssh",
        "n8n-nodes-base.localFileTrigger",
        "n8n-nodes-base.readWriteFile",
    }

    def test_workflow_templates_valid_and_hardened(self):
        for filename in ("paperless-taxonomy.json", "paperless-upload.json"):
            path = WORKFLOW_DIR / filename
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("$env", raw, f"{filename} must not rely on blocked $env access")
            wf = json.loads(raw)
            self.assertFalse(wf["active"])
            self.assertFalse(wf["settings"]["availableInMCP"])

            node_names = {node["name"] for node in wf["nodes"]}
            for node in wf["nodes"]:
                self.assertNotIn(node["type"], self.BANNED_NODES)

            for source, outputs in wf["connections"].items():
                self.assertIn(source, node_names, f"Unknown source node {source} in {filename}")
                for branch_list in outputs.get("main", []):
                    for target in branch_list:
                        self.assertIn(target["node"], node_names, f"Unknown target {target['node']} in {filename}")


if __name__ == "__main__":
    unittest.main()
