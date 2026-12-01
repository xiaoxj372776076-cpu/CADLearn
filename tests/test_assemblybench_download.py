"""No-network fixtures for bounded range acquisition and raw-member safety."""

from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
import io
import json
from pathlib import Path
import stat
import struct
import tempfile
import time
import unittest
from unittest.mock import patch
import warnings
from urllib.error import HTTPError
import zipfile

from cadlearn.assemblybench_download import (
    AcquisitionError, ARCHIVE_MD5, DOWNLOAD_URL, GENERATOR, JSON_ROLES,
    MAX_MEMBER_BYTES, MAX_RANGE_BYTES, Member, PREFIX, RangeClient, Span,
    choose_cases, digest, extract_member, forecast, install_original,
    materialize, parse_directory_tail, plan_ranges, read_directory,
    safe_path, source_record, write_generated_json,
)


class StreamingBuffer(io.BytesIO):
    def seek(self, *args):
        raise OSError("not seekable")


def make_archive(ids=("1069",), *, streaming=False, compression=zipfile.ZIP_DEFLATED,
                 extra_member=None):
    buffer = StreamingBuffer() if streaming else io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
        for source_id in ids:
            base = PREFIX + source_id + "/"
            archive.writestr(base + "order.json", '["000", "001"]')
            for name in JSON_ROLES:
                if name != "order.json":
                    archive.writestr(base + name, '{"fixture": true}')
            for part_id in ("000", "001"):
                archive.writestr(base + f"objs_normalized/{part_id}.obj",
                                 "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
        archive.writestr("data/checkpoints/unsafe.ckpt", "not a geometry asset")
        archive.writestr(PREFIX + "1069/script.py", "raise RuntimeError('must not execute')")
        if extra_member:
            archive.writestr(*extra_member)
    data = buffer.getvalue()
    span, count = parse_directory_tail(data, len(data))
    cases, excluded = read_directory(data[span.start:span.stop], count)
    return data, cases, excluded, span, count


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeResponse:
    def __init__(self, data, start, stop, archive_bytes, *, status=206, headers=None,
                 url=DOWNLOAD_URL):
        self.data = io.BytesIO(data)
        self.status = status
        self.headers = {"Content-Range": f"bytes {start}-{stop - 1}/{archive_bytes}",
                        "Content-Length": str(stop - start)}
        if headers:
            self.headers.update(headers)
        self.url = url
        self.read_calls = 0

    def read(self, size):
        self.read_calls += 1
        return self.data.read(size)

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class DirectoryTests(unittest.TestCase):
    def test_real_zip_member_roles_and_source_instances(self):
        data, cases, excluded, span, count = make_archive()
        self.assertEqual(set(cases), {"1069"})
        self.assertEqual(set(cases["1069"]), set(JSON_ROLES) | {
            "objs_normalized/000.obj", "objs_normalized/001.obj"})
        self.assertFalse(excluded)
        self.assertEqual(count, 10)
        self.assertGreater(span.start, 0)
        self.assertLess(span.stop, len(data))

    def test_zip64_tail_fields_are_used_for_large_member_count(self):
        archive_bytes = 1_000_000
        zip64 = struct.pack("<4sQ2H2L4Q", b"PK\x06\x06", 44, 45, 45, 0, 0,
                            600372, 600372, 10000, 20000)
        position = archive_bytes - 98
        locator = struct.pack("<4sLQL", b"PK\x06\x07", 0, position, 1)
        eocd = struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 65535, 65535,
                          10000, 20000, 0)
        span, count = parse_directory_tail(zip64 + locator + eocd, archive_bytes)
        self.assertEqual(span, Span(20000, 30000))
        self.assertEqual(count, 600372)

    def test_invalid_end_records_rejected(self):
        data, _, _, _, _ = make_archive()
        with self.assertRaises(AcquisitionError):
            parse_directory_tail(b"not a zip", 100)
        with self.assertRaises(AcquisitionError):
            parse_directory_tail(data + b"unbound trailer", len(data) + 15)
        bad = bytearray(data)
        end = bad.rfind(b"PK\x05\x06")
        struct.pack_into("<H", bad, end + 4, 1)
        with self.assertRaises(AcquisitionError):
            parse_directory_tail(bytes(bad), len(bad))

    def test_missing_required_json_excludes_case(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for part in ("000", "001"):
                archive.writestr(PREFIX + f"5/objs_normalized/{part}.obj", "v 0 0 0\n")
        data = buffer.getvalue()
        span, count = parse_directory_tail(data, len(data))
        cases, excluded = read_directory(data[span.start:span.stop], count)
        self.assertFalse(cases)
        self.assertEqual(excluded[0]["missing"], sorted(JSON_ROLES))

    def test_duplicate_essential_member_is_not_an_extra_case(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with self.assertRaises(AcquisitionError):
                make_archive(extra_member=(PREFIX + "1069/order.json", "[]"))

    def test_symlink_part_excludes_whole_case(self):
        info = zipfile.ZipInfo(PREFIX + "1069/objs_normalized/002.obj")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        _, cases, excluded, _, _ = make_archive(extra_member=(info, "../../outside"))
        self.assertFalse(cases)
        self.assertTrue(any(item["reason"] == "non_regular_member" for item in excluded))

    def test_truncated_or_wrong_count_directory_rejected(self):
        data, _, _, span, count = make_archive()
        with self.assertRaises(AcquisitionError):
            read_directory(data[span.start:span.stop - 1], count)
        with self.assertRaises(AcquisitionError):
            read_directory(data[span.start:span.stop], count + 1)

    def test_padded_numeric_source_id_is_ambiguous(self):
        with self.assertRaises(AcquisitionError):
            make_archive(ids=("01069",))


class ExtractionTests(unittest.TestCase):
    def test_seekable_and_streaming_zip_extract_without_execution(self):
        for streaming in (False, True):
            for compression in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                with self.subTest(streaming=streaming, compression=compression):
                    data, cases, _, _, _ = make_archive(streaming=streaming, compression=compression)
                    member = cases["1069"]["order.json"]
                    self.assertEqual(extract_member(member, data, 0), b'["000", "001"]')
                    self.assertEqual(bool(member.flags & 8), streaming)

    def test_local_filename_crc_and_method_are_checked(self):
        data, cases, _, _, _ = make_archive()
        member = cases["1069"]["order.json"]
        bad = bytearray(data)
        bad[member.offset + 30] ^= 1
        with self.assertRaises(AcquisitionError):
            extract_member(member, bytes(bad), 0)
        with self.assertRaises(AcquisitionError):
            extract_member(replace(member, crc32=member.crc32 ^ 1), data, 0)
        with self.assertRaises(AcquisitionError):
            extract_member(replace(member, method=0), data, 0)

    def test_unsupported_encrypted_symlink_and_expanding_member_rejected(self):
        data, cases, _, _, _ = make_archive()
        member = cases["1069"]["order.json"]
        for bad in (replace(member, flags=1), replace(member, mode=stat.S_IFLNK),
                    replace(member, size=MAX_MEMBER_BYTES + 1),
                    replace(member, size=1), replace(member, compressed_size=MAX_RANGE_BYTES + 1)):
            with self.subTest(bad=bad):
                with self.assertRaises(AcquisitionError):
                    extract_member(bad, data, 0)

    def test_truncated_range_and_extra_field_limit_rejected(self):
        data, cases, _, _, _ = make_archive()
        member = cases["1069"]["order.json"]
        with self.assertRaises(AcquisitionError):
            extract_member(member, data[:member.offset + 30], 0)
        bad = bytearray(data)
        struct.pack_into("<H", bad, member.offset + 28, 513)
        with self.assertRaises(AcquisitionError):
            extract_member(member, bytes(bad), 0)


class HttpTests(unittest.TestCase):
    def make_client(self, directory, response, budget=100, archive_bytes=10):
        clock = FakeClock()
        calls = []

        def opener(request, timeout):
            calls.append((request, timeout, clock.now))
            return response() if callable(response) else response

        client = RangeClient(Path(directory), max_total_bytes=budget,
                             archive_bytes=archive_bytes, opener=opener,
                             clock=clock.clock, sleeper=clock.sleep)
        return client, calls, clock

    def test_exact_partial_response_cached_with_hash_and_source(self):
        with tempfile.TemporaryDirectory() as directory:
            response = FakeResponse(b"abcd", 2, 6, 10)
            client, calls, _ = self.make_client(directory, response)
            self.assertEqual(client.fetch(Span(2, 6)), b"abcd")
            self.assertEqual(client.fetch(Span(2, 6)), b"abcd")
            self.assertEqual(len(calls), 1)
            self.assertEqual(client.downloaded_bytes, 4)
            self.assertEqual(client.cache_hits, 1)
            self.assertEqual(calls[0][0].get_header("Range"), "bytes=2-5")
            self.assertEqual(calls[0][1], 180)
            receipt = json.loads(client.cache_paths(Span(2, 6))[1].read_text())
            self.assertEqual(receipt["sha256"], digest(b"abcd"))
            self.assertEqual(receipt["url"], DOWNLOAD_URL)

    def test_200_is_rejected_before_reading_any_large_body(self):
        with tempfile.TemporaryDirectory() as directory:
            response = FakeResponse(b"many unwanted bytes", 2, 6, 10, status=200)
            client, _, _ = self.make_client(directory, response)
            with self.assertRaises(AcquisitionError):
                client.fetch(Span(2, 6))
            self.assertEqual(response.read_calls, 0)
            self.assertEqual(client.downloaded_bytes, 0)

    def test_mismatched_range_length_encoding_or_redirect_rejected(self):
        failures = [{"headers": {"Content-Range": "bytes 2-5/11"}},
                    {"headers": {"Content-Length": "5"}},
                    {"headers": {"Content-Encoding": "gzip"}},
                    {"url": "https://other.example/asset"}]
        for kwargs in failures:
            with self.subTest(kwargs=kwargs), tempfile.TemporaryDirectory() as directory:
                response = FakeResponse(b"abcd", 2, 6, 10, **kwargs)
                client, _, _ = self.make_client(directory, response)
                with self.assertRaises(AcquisitionError):
                    client.fetch(Span(2, 6))
                self.assertEqual(response.read_calls, 0)

    def test_truncated_and_oversized_bodies_are_not_cached(self):
        for data in (b"ab", b"abcde"):
            with self.subTest(data=data), tempfile.TemporaryDirectory() as directory:
                client, _, _ = self.make_client(directory, FakeResponse(data, 2, 6, 10))
                with self.assertRaises(AcquisitionError):
                    client.fetch(Span(2, 6))
                self.assertFalse(client.cache_paths(Span(2, 6))[0].exists())

    def test_hash_changed_or_incomplete_cache_is_not_redownloaded(self):
        with tempfile.TemporaryDirectory() as directory:
            client, calls, _ = self.make_client(directory, FakeResponse(b"abcd", 2, 6, 10))
            client.fetch(Span(2, 6))
            path, receipt = client.cache_paths(Span(2, 6))
            path.write_bytes(b"evil")
            with self.assertRaises(AcquisitionError):
                client.fetch(Span(2, 6))
            self.assertEqual(len(calls), 1)
            receipt.unlink()
            with self.assertRaises(AcquisitionError):
                client.fetch(Span(2, 6))

    def test_rate_limit_backoff_and_budget_include_retry_requests(self):
        with tempfile.TemporaryDirectory() as directory:
            attempts = []

            def response():
                attempts.append(1)
                if len(attempts) == 1:
                    headers = Message()
                    headers["Retry-After"] = "60"
                    raise HTTPError(DOWNLOAD_URL, 429, "rate limited", headers, None)
                return FakeResponse(b"abcd", 2, 6, 10)

            client, calls, clock = self.make_client(directory, response)
            self.assertEqual(client.fetch(Span(2, 6)), b"abcd")
            self.assertIn(60, clock.sleeps)
            self.assertEqual(client.requested_bytes, 8)
            self.assertEqual(len(calls), 2)

    def test_retry_budget_stops_before_second_request(self):
        with tempfile.TemporaryDirectory() as directory:
            def response():
                raise HTTPError(DOWNLOAD_URL, 503, "busy", Message(), None)

            client, calls, _ = self.make_client(directory, response, budget=4)
            with self.assertRaisesRegex(AcquisitionError, "budget"):
                client.fetch(Span(2, 6))
            self.assertEqual(len(calls), 1)

    def test_delay_gate_shared_between_sequential_requests(self):
        with tempfile.TemporaryDirectory() as directory:
            clock = FakeClock()
            times = []

            def opener(request, timeout):
                start, end = map(int, request.get_header("Range")[6:].split("-"))
                times.append(clock.now)
                return FakeResponse(b"x" * (end - start + 1), start, end + 1, 10)

            client = RangeClient(Path(directory), max_total_bytes=100, archive_bytes=10,
                                 opener=opener, clock=clock.clock, sleeper=clock.sleep)
            for start in (0, 1, 2):
                client.fetch(Span(start, start + 1))
            self.assertAlmostEqual(times[1] - times[0], 0.8)
            self.assertAlmostEqual(times[2] - times[1], 0.8)

    def test_request_bounds_and_excessive_backoff_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            client, calls, _ = self.make_client(directory, FakeResponse(b"a", 0, 1, 10))
            for span in (Span(-1, 1), Span(5, 11), Span(1, 1)):
                with self.assertRaises(AcquisitionError):
                    client.fetch(span)
            self.assertFalse(calls)
            with self.assertRaises(AcquisitionError):
                client._retry_delay("121", 0)
            with self.assertRaises(AcquisitionError):
                client._retry_delay("nan", 0)

    def test_real_worker_threads_share_one_rate_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            times = []

            def opener(request, timeout):
                start, end = map(int, request.get_header("Range")[6:].split("-"))
                times.append(time.monotonic())
                return FakeResponse(b"x" * (end - start + 1), start, end + 1, 10)

            client = RangeClient(Path(directory), max_total_bytes=100, archive_bytes=10, opener=opener)
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(client.fetch, (Span(0, 1), Span(1, 2), Span(2, 3))))
            self.assertEqual(len(times), 3)
            self.assertTrue(all(b - a >= 0.75 for a, b in zip(times, times[1:])))

    def test_permanent_http_failure_stops_after_three_attempts(self):
        with tempfile.TemporaryDirectory() as directory:
            def response():
                raise HTTPError(DOWNLOAD_URL, 503, "busy", Message(), None)

            client, calls, _ = self.make_client(directory, response)
            with self.assertRaises(AcquisitionError):
                client.fetch(Span(2, 6))
            self.assertEqual(len(calls), 3)


class CollectionTests(unittest.TestCase):
    def test_safe_paths_and_original_preservation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("../escape", "/absolute", "a\\b", "a/../b", "a//b", "a:b", ""):
                with self.subTest(name=name):
                    with self.assertRaises(AcquisitionError):
                        safe_path(root, name)
            path = safe_path(root, "originals/one.obj")
            install_original(path, b"original")
            install_original(path, b"original")
            with self.assertRaises(AcquisitionError):
                install_original(path, b"changed")
            self.assertEqual(path.read_bytes(), b"original")
            (root / "link").symlink_to(root / "originals", target_is_directory=True)
            with self.assertRaises(AcquisitionError):
                safe_path(root, "link/one.obj")

    def test_generated_receipt_cannot_replace_manual_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipt.json"
            path.write_text('{"manual": true}')
            with self.assertRaises(AcquisitionError):
                write_generated_json(path, {"generated_by": GENERATOR}, replace=True)
            self.assertEqual(json.loads(path.read_text()), {"manual": True})

    def test_selection_is_reproducible_distinct_source_ids_not_file_count(self):
        _, cases, _, _, _ = make_archive(ids=("1", "2", "3", "4"))
        selected = choose_cases(cases, 3)
        self.assertEqual(selected, choose_cases(cases, 3))
        self.assertEqual(len(set(selected)), 3)
        with self.assertRaises(AcquisitionError):
            choose_cases(cases, 5)
        members = [member for source_id in selected for member in cases[source_id].values()]
        groups = plan_ranges(members)
        estimate = forecast(cases, selected, groups, {})
        self.assertEqual(estimate["selected_count"], 3)
        self.assertEqual(estimate["part_count_distribution"], {"2": 3})
        self.assertEqual(estimate["essential_file_count"], 24)
        self.assertTrue(all(span.size <= MAX_RANGE_BYTES for span, _ in groups))
        self.assertIn("geometric_deduplication", estimate["deduplication"])

    def test_materialization_schema_and_digests_do_not_claim_whole_md5_verified(self):
        data, cases, _, span, count = make_archive(streaming=True)
        source = source_record("a" * 64, span, count, "b" * 64)
        members = list(cases["1069"].values())

        class Client:
            requested_bytes = len(data)
            downloaded_bytes = len(data)
            request_count = 1
            cache_hits = 0

            def fetch(self, requested):
                return data

        with tempfile.TemporaryDirectory() as directory:
            result = materialize(Client(), Path(directory), cases, ["1069"],
                                 [(Span(0, len(data)), members)], source, {}, [],
                                 workers=1, resume=False)
            self.assertEqual(result["schema_version"], 1)
            self.assertEqual(result["source"]["archive_publisher_md5"], ARCHIVE_MD5)
            self.assertEqual(result["source"]["archive_digest_verification"], "publisher_md5_not_locally_verified")
            self.assertEqual(result["summary"]["downloaded_complete_cases"], 1)
            case = result["cases"][0]
            self.assertEqual(case["id"], "ab-1069")
            self.assertEqual(case["part_instance_count"], 2)
            self.assertIsNone(case["unique_cad_definition_count"])
            self.assertEqual({p["id"] for p in case["parts"]}, {"000", "001"})
            self.assertEqual({f["role"] for f in case["files"]}, set(JSON_ROLES.values()) | {"part"})
            for item in case["files"]:
                self.assertEqual(digest((Path(directory) / item["path"]).read_bytes()), item["sha256"])
            self.assertFalse((Path(directory) / "unsafe.ckpt").exists())

    def test_changed_existing_original_marks_case_failed_without_overwriting(self):
        data, cases, _, _, _ = make_archive()
        members = list(cases["1069"].values())

        class Client:
            requested_bytes = downloaded_bytes = request_count = cache_hits = 0

            def fetch(self, requested):
                return data

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            changed = root / "originals/ab-1069/order.json"
            changed.parent.mkdir(parents=True)
            changed.write_bytes(b"user change")
            result = materialize(Client(), root, cases, ["1069"], [(Span(0, len(data)), members)],
                                 {"central_directory_sha256": "fixed", "flow_type": "test"}, {}, [],
                                 workers=1, resume=False)
            self.assertEqual(result["summary"]["downloaded_complete_cases"], 0)
            self.assertEqual(result["summary"]["failed_cases"], 1)
            self.assertEqual(changed.read_bytes(), b"user change")

    def test_resume_requires_matching_generated_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "collection.json").write_text(json.dumps({
                "generated_by": GENERATOR, "source": {"central_directory_sha256": "old"}}))
            with self.assertRaises(AcquisitionError):
                materialize(None, root, {}, [], [], {"central_directory_sha256": "different"}, {}, [],
                            workers=1, resume=True)


if __name__ == "__main__":
    unittest.main()
