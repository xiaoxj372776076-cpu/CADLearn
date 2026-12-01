"""Offline downloader tests; public downloads are not ML-authorized data."""

from __future__ import annotations

import hashlib
import io
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from collect_public import PublicDownloader, ReviewedRedirectHandler, digest_file


STEP_BYTES = (
    b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
)
ALLOW_ROBOTS = b"User-agent: *\nAllow: /\n"


class FakeResponse(io.BytesIO):
    def __init__(self, url: str, body: bytes, content_type: str = "application/octet-stream"):
        super().__init__(body)
        self.url = url
        self.headers = {"Content-Type": content_type, "Content-Length": str(len(body))}

    def geturl(self) -> str:
        return self.url


class PublicDownloaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.output = Path(self.temporary.name) / "corpus"
        self.opener = Mock()
        self.opener.open.side_effect = AssertionError("No unconfigured network request is allowed")
        self.build_patch = patch("collect_public.urllib.request.build_opener", return_value=self.opener)
        self.build_opener = self.build_patch.start()
        self.addCleanup(self.build_patch.stop)
        self.sleep_patch = patch("collect_public.time.sleep")
        self.sleep_patch.start()
        self.addCleanup(self.sleep_patch.stop)
        self.stdout = io.StringIO()
        self.redirector = redirect_stdout(self.stdout)
        self.redirector.__enter__()
        self.addCleanup(self.redirector.__exit__, None, None, None)

    def downloader(self, max_total_bytes: int = 1024 * 1024) -> PublicDownloader:
        return PublicDownloader(self.output, delay=0, max_file_bytes=1024 * 1024, max_total_bytes=max_total_bytes)

    @staticmethod
    def item(url: str = "https://example.invalid/public/part.step", **changes) -> dict:
        return {
            "download_url": url,
            "source_page": "https://example.invalid/public/catalog",
            "title": "Synthetic test part",
            "public_download_reviewed": True,
            "training_permission": "unverified",
            **changes,
        }

    def responses(self, url: str, body: bytes = STEP_BYTES, robots: bytes = ALLOW_ROBOTS) -> None:
        self.opener.open.side_effect = [
            FakeResponse("https://example.invalid/robots.txt", robots, "text/plain"),
            FakeResponse(url, body),
        ]

    def test_unreviewed_links_are_rejected_before_network(self) -> None:
        downloader = self.downloader()
        for value in (None, False, "true", 1):
            with self.subTest(public_download_reviewed=value):
                downloader.download(self.item(public_download_reviewed=value))
                self.assertEqual(downloader.records[-1]["status"], "skipped")
                self.assertIn("not reviewed", downloader.records[-1]["reason"])
        self.build_opener.assert_not_called()
        self.opener.open.assert_not_called()

    def test_explicitly_prohibited_dataset_use_is_rejected_before_network(self) -> None:
        downloader = self.downloader()
        downloader.download(self.item(training_permission="explicitly_prohibited"))
        self.assertEqual(downloader.records[-1]["status"], "skipped")
        self.assertIn("prohibits intended dataset use", downloader.records[-1]["reason"])
        self.build_opener.assert_not_called()
        self.opener.open.assert_not_called()

    def test_nonpublic_urls_and_embedded_credentials_are_rejected(self) -> None:
        downloader = self.downloader()
        for url in (
            "file:///tmp/part.step",
            "ftp://example.invalid/part.step",
            "https://user:password@example.invalid/part.step",
        ):
            with self.subTest(url=url):
                downloader.download(self.item(url))
                self.assertEqual(downloader.records[-1]["status"], "skipped")
                self.assertIn("not a public HTTP URL", downloader.records[-1]["reason"])
        self.opener.open.assert_not_called()

    def test_download_records_hash_and_pending_rights_not_training_authorization(self) -> None:
        item = self.item()
        self.responses(item["download_url"])
        downloader = self.downloader()
        downloader.download(item)
        record = downloader.records[-1]
        self.assertEqual(record["status"], "downloaded")
        self.assertEqual(record["sha256"], hashlib.sha256(STEP_BYTES).hexdigest())
        self.assertEqual(record["bytes"], len(STEP_BYTES))
        self.assertEqual(digest_file(self.output / record["relative_path"]), record["sha256"])
        self.assertEqual(record["training_permission"], "unverified")
        self.assertEqual(record["dataset_status"], "raw_reference_only_pending_rights_review")
        self.assertFalse(record["generated_cadquery_available"])
        self.assertFalse(record["assembly_sequence_available"])
        summary = downloader.summarize()
        self.assertIn("does not grant ML training", summary["rights"])

    def test_verified_existing_file_is_skipped_on_resume_without_network(self) -> None:
        item = self.item()
        self.responses(item["download_url"])
        first = self.downloader()
        first.download(item)
        self.assertEqual(first.records[-1]["status"], "downloaded")
        self.opener.open.reset_mock()
        self.build_opener.reset_mock()
        resumed = self.downloader()
        resumed.download(item)
        self.assertEqual(len(resumed.records), 1)
        self.assertIn("already_downloaded", self.stdout.getvalue())
        self.build_opener.assert_not_called()
        self.opener.open.assert_not_called()

    def test_corrupted_existing_file_is_not_silently_skipped(self) -> None:
        item = self.item()
        self.responses(item["download_url"])
        first = self.downloader()
        first.download(item)
        (self.output / first.records[-1]["relative_path"]).write_bytes(b"corrupt")
        self.responses(item["download_url"])
        self.opener.open.reset_mock()
        resumed = self.downloader()
        resumed.download(item)
        self.assertGreater(self.opener.open.call_count, 0)
        latest = resumed.records[-1]
        if latest["status"] == "downloaded":
            self.assertEqual(digest_file(self.output / latest["relative_path"]), latest["sha256"])
        else:
            self.assertEqual(latest["status"], "failed")
            self.assertIn("hash mismatch", latest["reason"])

    def test_invalid_step_signature_is_rejected(self) -> None:
        item = self.item()
        self.responses(item["download_url"], b"This is not a STEP file")
        downloader = self.downloader()
        downloader.download(item)
        self.assertEqual(downloader.records[-1]["status"], "failed")
        self.assertIn("invalid STEP signature", downloader.records[-1]["reason"])
        self.assertFalse(list((self.output / "assets").glob("*")))

    def test_invalid_pdf_signature_is_rejected(self) -> None:
        item = self.item("https://example.invalid/public/drawing.pdf")
        self.responses(item["download_url"], b"This is not a PDF file")
        downloader = self.downloader()
        downloader.download(item)
        self.assertEqual(downloader.records[-1]["status"], "failed")
        self.assertIn("invalid PDF signature", downloader.records[-1]["reason"])
        self.assertFalse(list((self.output / "assets").glob("*")))

    def test_html_challenge_is_not_saved_as_cad_and_stops_host(self) -> None:
        item = self.item()
        self.responses(item["download_url"], b"<!doctype html><html>Please log in</html>")
        downloader = self.downloader()
        downloader.download(item)
        self.assertEqual(downloader.records[-1]["status"], "failed")
        self.assertIn("HTML login/challenge", downloader.records[-1]["reason"])
        self.assertIn("example.invalid", downloader.blocked_hosts)
        self.opener.open.reset_mock()
        downloader.download(self.item("https://example.invalid/public/other.step"))
        self.assertEqual(downloader.records[-1]["status"], "skipped")
        self.opener.open.assert_not_called()

    def test_duplicate_urls_preserve_provenance_but_store_one_file(self) -> None:
        first_item = self.item()
        second_item = self.item("https://example.invalid/public/same-part.step")
        self.responses(first_item["download_url"])
        downloader = self.downloader()
        downloader.download(first_item)
        self.opener.open.side_effect = [FakeResponse(second_item["download_url"], STEP_BYTES)]
        downloader.download(second_item)
        self.assertEqual([r["status"] for r in downloader.records], ["downloaded", "downloaded"])
        self.assertFalse(downloader.records[0]["deduplicated"])
        self.assertTrue(downloader.records[1]["deduplicated"])
        self.assertEqual(downloader.records[0]["relative_path"], downloader.records[1]["relative_path"])
        self.assertEqual(len(list((self.output / "assets").glob("*"))), 1)
        summary = downloader.summarize()
        self.assertEqual(summary["downloaded_urls"], 2)
        self.assertEqual(summary["unique_files"], 1)
        self.assertEqual(summary["unique_bytes"], len(STEP_BYTES))

    def test_disk_budget_counts_unique_bytes_after_dedup_and_resume(self) -> None:
        first_item = self.item()
        second_item = self.item("https://example.invalid/public/same-part.step")
        self.responses(first_item["download_url"])
        downloader = self.downloader()
        downloader.download(first_item)
        self.opener.open.side_effect = [FakeResponse(second_item["download_url"], STEP_BYTES)]
        downloader.download(second_item)
        self.assertEqual(downloader.total_bytes, len(STEP_BYTES))
        self.assertEqual(self.downloader().total_bytes, len(STEP_BYTES))

    def test_robots_disallow_prevents_model_request(self) -> None:
        item = self.item("https://example.invalid/private/part.step")
        self.opener.open.side_effect = [
            FakeResponse("https://example.invalid/robots.txt", b"User-agent: *\nDisallow: /private/\n", "text/plain")
        ]
        downloader = self.downloader()
        downloader.download(item)
        self.assertEqual(downloader.records[-1]["status"], "skipped")
        self.assertEqual(self.opener.open.call_count, 1)
        self.assertEqual(self.opener.open.call_args.args[0].full_url, "https://example.invalid/robots.txt")

    def test_robots_challenge_fails_closed(self) -> None:
        self.opener.open.side_effect = [
            FakeResponse("https://example.invalid/robots.txt", b"<html>Access denied</html>", "text/html")
        ]
        downloader = self.downloader()
        downloader.download(self.item())
        self.assertEqual(downloader.records[-1]["status"], "skipped")
        self.assertIn("robots endpoint returned HTML", downloader.records[-1]["reason"])
        self.assertEqual(self.opener.open.call_count, 1)

    def test_robots_404_is_distinguished_from_a_challenge(self) -> None:
        item = self.item()
        self.opener.open.side_effect = [
            urllib.error.HTTPError("https://example.invalid/robots.txt", 404, "Not found", {}, None),
            FakeResponse(item["download_url"], STEP_BYTES),
        ]
        downloader = self.downloader()
        downloader.download(item)
        self.assertEqual(downloader.records[-1]["status"], "downloaded")
        self.assertEqual(downloader.records[-1]["robots_review"], "robots_not_published")

    def test_rate_limit_stops_future_requests_to_same_host(self) -> None:
        item = self.item()
        self.opener.open.side_effect = [
            FakeResponse("https://example.invalid/robots.txt", ALLOW_ROBOTS, "text/plain"),
            urllib.error.HTTPError(item["download_url"], 429, "Too many requests", {}, None),
        ]
        downloader = self.downloader()
        downloader.download(item)
        self.assertEqual(downloader.records[-1]["status"], "failed")
        self.assertIn("HTTP 429", downloader.records[-1]["reason"])
        self.opener.open.reset_mock()
        downloader.download(self.item("https://example.invalid/public/other.step"))
        self.assertEqual(downloader.records[-1]["status"], "skipped")
        self.opener.open.assert_not_called()

    def test_invalid_zip_is_rejected_without_orphaned_asset(self) -> None:
        item = self.item("https://example.invalid/public/models.zip")
        self.responses(item["download_url"], b"not a zip archive")
        downloader = self.downloader()
        downloader.download(item)
        self.assertEqual(downloader.records[-1]["status"], "failed")
        self.assertFalse(list((self.output / "assets").glob("*")))

    def test_valid_zip_inventory_is_recorded_without_extraction(self) -> None:
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("part.step", STEP_BYTES)
        item = self.item("https://example.invalid/public/models.zip")
        self.responses(item["download_url"], data.getvalue())
        downloader = self.downloader()
        downloader.download(item)
        record = downloader.records[-1]
        self.assertEqual(record["status"], "downloaded")
        self.assertEqual(record["archive_entries"][0]["name"], "part.step")
        self.assertEqual(record["archive_entries"][0]["bytes"], len(STEP_BYTES))
        self.assertFalse((self.output / "part.step").exists())

    def test_unreviewed_redirect_host_is_rejected(self) -> None:
        handler = ReviewedRedirectHandler({"example.invalid"})
        request = urllib.request.Request("https://example.invalid/public/part.step")
        with self.assertRaisesRegex(ValueError, "Unreviewed redirect host"):
            handler.redirect_request(request, None, 302, "Found", {}, "https://unreviewed.invalid/part.step")

    def test_reviewed_redirect_without_robots_guard_fails_closed(self) -> None:
        handler = ReviewedRedirectHandler({"example.invalid"})
        request = urllib.request.Request("https://example.invalid/public/part.step")
        with self.assertRaisesRegex(ValueError, "separate robots review"):
            handler.redirect_request(request, None, 302, "Found", {}, "https://example.invalid/public/other.step")

    def test_download_installs_redirect_guard_that_rejects_disallowed_target(self) -> None:
        item = self.item()
        self.responses(item["download_url"], robots=b"User-agent: *\nDisallow: /private/\n")
        downloader = self.downloader()
        downloader.download(item)
        self.assertEqual(downloader.records[-1]["status"], "downloaded")
        handlers = [call.args[0] for call in self.build_opener.call_args_list]
        handler = next(value for value in handlers if isinstance(value, ReviewedRedirectHandler))
        self.opener.open.reset_mock()
        request = urllib.request.Request(item["download_url"])
        with self.assertRaisesRegex(ValueError, "blocked by robots review"):
            handler.redirect_request(request, None, 302, "Found", {}, "https://example.invalid/private/part.step")
        self.opener.open.assert_not_called()

    def test_reviewed_redirect_is_created_only_after_guard_approval(self) -> None:
        guard = Mock(return_value=(True, "robots_checked"))
        handler = ReviewedRedirectHandler({"example.invalid"}, redirect_guard=guard)
        request = urllib.request.Request("https://example.invalid/public/part.step")
        target = "https://example.invalid/public/other.step"
        redirected = handler.redirect_request(request, None, 302, "Found", {}, target)
        guard.assert_called_once_with(target)
        self.assertEqual(redirected.full_url, target)


if __name__ == "__main__":
    unittest.main()
