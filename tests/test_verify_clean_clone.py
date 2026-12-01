from contextlib import redirect_stdout
import csv
import gzip
import hashlib
import http.client
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("verify_clean_clone", ROOT / "tools/verify_clean_clone.py")
CLONE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CLONE)
DOCTOR_SPEC = importlib.util.spec_from_file_location("clone_doctor", ROOT / "tools/doctor.py")
DOCTOR = importlib.util.module_from_spec(DOCTOR_SPEC)
DOCTOR_SPEC.loader.exec_module(DOCTOR)

CASE_IDS = (
    "01_adjustabike", "02_scimitar", "03_makair_filter", "04_oct_spectrometer",
    "05_omi", "06_sprout", "07_lambda_cnc", "08_so101", "09_hemy", "10_axial_flux_motor",
)
INDUSTRIAL_CASE_MESHES = {
    "S01": ("s01-asm", "s01-ks", "s01-zr"),
    "S02": ("s02",),
    "S03": ("s03",),
    "S04": ("s04",),
    "S05": ("s05",),
}
INDUSTRIAL_PAGE = "reports/industrial-samples.html"
INDUSTRIAL_REVIEW = "reports/industrial-samples/review.json"
INDUSTRIAL_RESOURCES = [INDUSTRIAL_PAGE, INDUSTRIAL_REVIEW, "reports/industrial-samples/step-validation.json"] + [
    "reports/industrial-samples/meshes/" + mesh_id + ".json"
    for mesh_ids in INDUSTRIAL_CASE_MESHES.values() for mesh_id in mesh_ids
]


def encoded(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("utf-8")


def record(path, data):
    return {"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


class CloneUnitTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve() / "CADLearn"
        self.root.mkdir()
        for target, name in ((CLONE.subprocess, "run"), (CLONE.subprocess, "Popen"),
                             (CLONE.http.client, "HTTPConnection"), (CLONE.os, "kill")):
            guard = patch.object(target, name, side_effect=AssertionError("Unmocked " + name))
            guard.start()
            self.addCleanup(guard.stop)


class CloneCommandTests(CloneUnitTest):
    def test_clean_environment_drops_python_conda_cadlearn_and_git_overrides(self):
        source = {"PATH": "/usr/bin:/bin", "HOME": "/fixture/home", "KEEP": "visible",
                  "PYTHONPATH": "/outside/source", "PYTHONHOME": "/outside/runtime",
                  "VIRTUAL_ENV": "/outside/venv", "CONDA_PREFIX": "/outside/conda",
                  "CONDA_DEFAULT_ENV": "outside", "CADLEARN_REAL_ASSET_SMOKE": "1",
                  "CADLEARN_OTHER": "outside", "GIT_DIR": "/outside/.git",
                  "GIT_WORK_TREE": "/outside/tree", "GIT_INDEX_FILE": "/outside/index",
                  "GIT_OBJECT_DIRECTORY": "/outside/objects", "GIT_ALTERNATE_OBJECT_DIRECTORIES": "/outside/borrowed",
                  "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.worktree", "GIT_CONFIG_VALUE_0": "/outside"}
        with patch.dict(CLONE.os.environ, source, clear=True):
            environment = CLONE.clean_environment()
        self.assertEqual(environment["PATH"], source["PATH"])
        self.assertEqual(environment["KEEP"], "visible")
        self.assertEqual(environment["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual({key: value for key, value in environment.items() if key.startswith("GIT_")},
                         {"GIT_TERMINAL_PROMPT": "0"})
        self.assertFalse(any(key.startswith("CADLEARN_") for key in environment))
        for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CONDA_PREFIX", "CONDA_DEFAULT_ENV"):
            self.assertNotIn(key, environment)
        self.assertEqual(source["GIT_DIR"], "/outside/.git")

    def test_run_checked_preserves_cwd_environment_and_timeout(self):
        environment = {"PATH": "/fixture/bin"}
        response = SimpleNamespace(returncode=0, stdout="actual stdout", stderr="diagnostic")
        with patch.object(CLONE.subprocess, "run", return_value=response) as run:
            self.assertEqual(CLONE.run_checked(["fixture", "--check"], self.root, environment, timeout=17), "actual stdout")
        run.assert_called_once_with(["fixture", "--check"], cwd=self.root, env=environment,
                                    capture_output=True, text=True, timeout=17, check=False)

    def test_nonzero_command_never_becomes_a_successful_receipt(self):
        response = SimpleNamespace(returncode=7, stdout="failed output", stderr="failed diagnostic")
        with patch.object(CLONE.subprocess, "run", return_value=response):
            with self.assertRaises(CLONE.CloneVerificationError) as error:
                CLONE.run_checked(["fixture"], self.root, {})
        self.assertIn("failed output", str(error.exception))
        self.assertIn("failed diagnostic", str(error.exception))

    def test_command_timeout_propagates_to_the_cli_failure_boundary(self):
        with patch.object(CLONE.subprocess, "run", side_effect=subprocess.TimeoutExpired("fixture", 17)):
            with self.assertRaises(subprocess.TimeoutExpired):
                CLONE.run_checked(["fixture"], self.root, {})

    def test_checked_json_requires_exact_success_and_empty_errors(self):
        good = {"passed": True, "errors": [], "count": 10}
        self.assertEqual(CLONE.checked_json(json.dumps(good), "snapshot"), good)
        prepared = {"status": "ok", "errors": []}
        self.assertEqual(CLONE.checked_json(json.dumps(prepared), "prepare", field="status", expected="ok"), prepared)
        for value in ([], None, {"passed": False, "errors": []}, {"passed": 1, "errors": []},
                      {"passed": "true", "errors": []}, {"errors": []},
                      {"passed": True, "errors": ["failure"]}, {"passed": True, "errors": ""}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                CLONE.checked_json(json.dumps(value), "snapshot")
        with self.assertRaises(ValueError):
            CLONE.checked_json("not JSON", "snapshot")


class CloneRequestTests(CloneUnitTest):
    def setUp(self):
        super().setUp()
        self.body = b"actual HTTP snapshot bytes"
        self.file = record("reports/cad-atlas.html", self.body)
        self.headers = {"Content-Length": str(len(self.body)), "Content-Type": "text/html; charset=utf-8",
                        "X-CADLearn-Instance": "unit-instance", "X-CADLearn-Pid": "424242"}

    def response(self, status=200, body=None, headers=None):
        response = Mock(status=status)
        values = self.headers if headers is None else headers
        response.getheader.side_effect = values.get
        response.read.side_effect = [self.body if body is None else body, b""]
        connection = Mock()
        connection.getresponse.return_value = response
        return connection, response

    def call(self, connection, *, method="GET", record_value=None, expected=200):
        with patch.object(CLONE.http.client, "HTTPConnection", return_value=connection) as factory:
            result = CLONE.request(34343, "/reports/cad-atlas.html", expected,
                                   self.file if record_value is None else record_value, method=method,
                                   instance="unit-instance", pid=424242, content_type="text/html")
        factory.assert_called_once_with("127.0.0.1", 34343, timeout=CLONE.HTTP_TIMEOUT)
        connection.close.assert_called_once_with()
        return result

    def test_get_checks_status_length_content_hash_mime_and_child_identity(self):
        connection, response = self.response()
        result = self.call(connection)
        self.assertEqual(result["status"], 200)
        self.assertEqual(result["sha256"], self.file["sha256"])
        self.assertEqual(response.read.call_count, 2)

    def test_head_checks_headers_without_claiming_a_body_hash(self):
        connection, response = self.response()
        result = self.call(connection, method="HEAD")
        response.read.assert_not_called()
        self.assertNotIn("sha256", result)

    def test_wrong_status_and_length_fail_and_close_connection(self):
        for status, headers in ((404, self.headers), (200, {**self.headers, "Content-Length": "0"}),
                                (200, {key: value for key, value in self.headers.items() if key != "Content-Length"})):
            with self.subTest(status=status, headers=headers):
                connection, _ = self.response(status=status, headers=headers)
                with self.assertRaises(CLONE.CloneVerificationError):
                    self.call(connection)
                connection.close.assert_called_once_with()

    def test_short_overlong_and_wrong_hash_bodies_cannot_pass(self):
        for body in (self.body[:-1], self.body + b"extra", b"x" * len(self.body)):
            with self.subTest(body=body):
                connection, _ = self.response(body=body)
                with self.assertRaises(CLONE.CloneVerificationError):
                    self.call(connection)
                connection.close.assert_called_once_with()

    def test_wrong_or_missing_child_identity_is_not_our_temporary_site(self):
        for key, value in (("X-CADLearn-Instance", "another-instance"), ("X-CADLearn-Pid", "999999"),
                           ("X-CADLearn-Instance", None), ("X-CADLearn-Pid", None)):
            with self.subTest(key=key, value=value):
                headers = {**self.headers, key: value}
                connection, _ = self.response(headers=headers)
                with self.assertRaises(CLONE.CloneVerificationError):
                    self.call(connection)
                connection.close.assert_called_once_with()

    def test_wrong_mime_type_cannot_pass_with_matching_bytes(self):
        connection, _ = self.response(headers={**self.headers, "Content-Type": "text/plain"})
        with self.assertRaises(CLONE.CloneVerificationError):
            self.call(connection)
        connection.close.assert_called_once_with()

    def test_http_exception_reports_request_path_and_closes_connection(self):
        connection, _ = self.response()
        connection.getresponse.side_effect = http.client.HTTPException("broken HTTP")
        with self.assertRaisesRegex(CLONE.CloneVerificationError,
                                    r"HTTP GET /reports/cad-atlas\.html: HTTPException: broken HTTP"):
            self.call(connection)
        connection.close.assert_called_once_with()

    def test_network_failure_at_each_stage_reports_method_and_path(self):
        for stage in ("request", "getresponse", "read"):
            with self.subTest(stage=stage):
                connection, response = self.response()
                target = response if stage == "read" else connection
                getattr(target, stage).side_effect = TimeoutError("timed out")
                with self.assertRaisesRegex(CLONE.CloneVerificationError,
                                            r"HTTP GET /reports/cad-atlas\.html: TimeoutError: timed out"):
                    self.call(connection)
                connection.close.assert_called_once_with()

    def test_host_guard_request_uses_only_the_fixture_port(self):
        connection, _ = self.response(status=404)
        with patch.object(CLONE.http.client, "HTTPConnection", return_value=connection):
            result = CLONE.request(34343, "/", 404, method="HEAD", host="unapproved.example:34343",
                                   instance="unit-instance", pid=424242)
        self.assertEqual(result["status"], 404)
        self.assertIn("unapproved.example:34343", str(connection.request.call_args))
        connection.close.assert_called_once_with()


class CloneFixtureTest(CloneUnitTest):
    def setUp(self):
        super().setUp()
        self.cases = []
        self.catalog = {"schema_version": 1, "cases": []}
        self.contents = {path: b"fixture site" for path in (
            "reports/cad-atlas.html", "reports/assembly-motion.html", "reports/step-recovery-10.html")}
        for case_id in CASE_IDS:
            self.catalog["cases"].append({"id": case_id, "assembly_path": "a.step"})
            case = {"id": case_id, "scene_url": "assembly-motion/scenes/" + case_id + ".json.gz",
                    "video_url": "assembly-motion/media/" + case_id + "/animation.mp4",
                    "poster_url": "assembly-motion/media/" + case_id + "/poster.jpg",
                    "video_receipt_url": "assembly-motion/media/" + case_id + "/receipt.json",
                    "original_url": "../datasets/assemblies-public-10/originals/" + case_id + "/a.step"}
            self.cases.append(case)
            for field in ("scene_url", "video_url", "poster_url", "video_receipt_url"):
                self.contents["reports/" + case[field]] = b"fixture asset " + case_id.encode()
            self.contents["datasets/assemblies-public-10/originals/" + case_id + "/a.step"] = b"fixture STEP " + case_id.encode()
        self.contents["datasets/assemblies-public-10/catalog.json"] = encoded(self.catalog)
        self.contents["reports/assembly-motion/index.json"] = encoded({"schema_version": 1, "cases": self.cases})
        self.restored_path = "datasets/legacy-local/originals/large.step"
        self.restored_bytes = b"restored STEP fixture"
        self.restored_record = {**record(self.restored_path, self.restored_bytes),
                                "recipe_path": "datasets/legacy-local/rehydration.json", "recipe_sha256": "a" * 64}
        self.manifest = {"schema_version": 1, "generator": "cadlearn.check_repository",
                         "files": [record(path, data) for path, data in self.contents.items()],
                         "restored_files": [self.restored_record]}
        self.files = {item["path"]: item for item in self.manifest["files"] + self.manifest["restored_files"]}

    def materialize(self, root):
        # Only parsed metadata is materialized; mesh payloads and HTTP remain mocked.
        for path, data in self.contents.items():
            if (hasattr(self, "sequence_metadata_paths")
                    and (path.startswith(CLONE.SEQUENCE_DATA + "/") or path.startswith("reports/assembly-sequences"))
                    and path not in self.sequence_metadata_paths):
                continue
            if (hasattr(self, "ikea_metadata_paths")
                    and (path.startswith(CLONE.IKEA_DATA + "/") or path.startswith("reports/assembly-author-manuals/"))
                    and path not in self.ikea_metadata_paths):
                continue
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        manifest = root / CLONE.MANIFEST
        manifest.write_bytes(encoded(self.manifest))

    def add_industrial_review(self):
        self.industrial_review = {"schema_version": 1, "generator": "cadlearn.industrial_review", "cases": []}
        self.contents[INDUSTRIAL_PAGE] = b"<html>fixture industrial review</html>"
        self.contents["reports/industrial-samples/step-validation.json"] = encoded({"fixture": "STEP evidence"})
        for case_id, mesh_ids in INDUSTRIAL_CASE_MESHES.items():
            meshes = []
            for mesh_id in mesh_ids:
                relative = "reports/industrial-samples/meshes/" + mesh_id + ".json"
                data = encoded({"fixture_mesh": mesh_id})
                self.contents[relative] = data
                meshes.append({**record(relative, data), "id": mesh_id, "url": relative[len("reports/"):]})
            self.industrial_review["cases"].append({"id": case_id, "meshes": meshes})
        self.refresh_industrial_review()

    def refresh_industrial_review(self):
        self.contents[INDUSTRIAL_REVIEW] = encoded(self.industrial_review)
        self.refresh_records()

    def refresh_records(self):
        overrides = getattr(self, "record_overrides", {})
        self.manifest["files"] = [{**record(path, data), **overrides.get(path, {})} for path, data in self.contents.items()]
        self.files = {item["path"]: item for item in self.manifest["files"] + self.manifest["restored_files"]}

    def add_sequence(self, count=500):
        self.sequence_index = {"schema_version": 1, "minimum_target": 500, "cases": []}
        self.sequence_receipt = {"schema_version": 1, "source": {"dataset": "AssemblyBench", "version": "v1",
                                                                  "record_url": CLONE.SEQUENCE_SOURCE}, "cases": []}
        self.sequence_audit = {"schema_version": 1, "minimum_target": 500, "acquired_assembly_count": count,
                               "accepted_assembly_count": count, "local_physics_verified": False,
                               "excluded_invalid": [], "excluded_duplicates": [], "cases": []}
        self.sequence_metadata_paths = {CLONE.SEQUENCE_INDEX, CLONE.SEQUENCE_RECEIPT, CLONE.SEQUENCE_AUDIT, CLONE.SEQUENCE_CSV}
        self.contents[CLONE.SEQUENCE_PAGE] = b"<html>fixture AssemblyBench collection</html>"
        for number in range(count):
            source_id, case_id, order = str(number), "ab-" + str(number), ["0", "1"]
            prefix = "originals/" + case_id + "/"
            source_files = []
            for role in CLONE.SEQUENCE_JSON_ROLES:
                path = prefix + role + ".json"
                data = encoded(order if role == "order" else {"fixture_role": role, "source_id": source_id})
                self.contents[CLONE.SEQUENCE_DATA + "/" + path] = data
                source_files.append({**record(path, data), "role": role})
            parts = []
            for part_id in order:
                path = prefix + "objs_normalized/" + part_id + ".obj"
                data = ("# source " + source_id + " part " + part_id + "\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n").encode()
                self.contents[CLONE.SEQUENCE_DATA + "/" + path] = data
                source_files.append({**record(path, data), "role": "part"})
                parts.append({"id": part_id, "label": "Fixture part " + part_id,
                              "url": "../" + CLONE.SEQUENCE_DATA + "/" + path})
            source = {"id": case_id, "source_id": source_id, "part_instance_count": 2, "files": source_files}
            self.sequence_receipt["cases"].append(source)
            scene_raw = encoded({"schema_version": 1, "id": case_id, "fixture": "source trajectory"})
            scene = gzip.compress(scene_raw, mtime=0)
            scene_digest = hashlib.sha256(scene).hexdigest()
            scene_path = "reports/assembly-sequences/scenes/" + case_id + "-" + scene_digest[:16] + ".json.gz"
            thumbnail = ('<svg xmlns="http://www.w3.org/2000/svg"><title>' + case_id + '</title></svg>').encode()
            thumb_digest = hashlib.sha256(thumbnail).hexdigest()
            thumb_path = "reports/assembly-sequences/thumbnails/" + case_id + "-" + thumb_digest[:16] + ".svg"
            row = {"id": case_id, "source_id": source_id, "source_dataset": "AssemblyBench v1",
                   "source_url": CLONE.SEQUENCE_SOURCE, "format": "OBJ", "part_instance_count": 2,
                   "independent_part_file_count": 2, "distinct_part_definition_count": None,
                   "order": order, "parts": parts, "sequence_kind": "research_generated_trajectory",
                   "local_physics_verified": False, "source_bundle_sha256": hashlib.sha256(encoded(source_files)).hexdigest(),
                   "geometry_fingerprint": hashlib.sha256(case_id.encode()).hexdigest(),
                   "scene_url": scene_path.removeprefix("reports/"), "scene_sha256": scene_digest, "scene_bytes": len(scene),
                   "scene_uncompressed_bytes": len(scene_raw), "scene_content_sha256": hashlib.sha256(scene_raw).hexdigest(),
                   "thumbnail_url": thumb_path.removeprefix("reports/")}
            for role in ("order", "motions", "manual"):
                row[role + "_url"] = "../" + CLONE.SEQUENCE_DATA + "/" + prefix + role + ".json"
            review = {key: row[key] for key in (
                "id", "source_id", "source_dataset", "source_url", "format", "part_instance_count", "independent_part_file_count",
                "distinct_part_definition_count", "sequence_kind", "local_physics_verified", "source_bundle_sha256", "geometry_fingerprint")}
            review.update({"schema_version": 1, "source_order": order,
                           "files": [{key: item[key] for key in ("path", "bytes", "sha256")} for item in source_files]})
            review_raw = encoded(review)
            review_path = CLONE.SEQUENCE_DATA + "/reviews/" + case_id + "-" + hashlib.sha256(review_raw).hexdigest()[:16] + ".json"
            self.contents[scene_path], self.contents[thumb_path], self.contents[review_path] = scene, thumbnail, review_raw
            self.sequence_metadata_paths.add(review_path)
            row["manifest_url"] = "../" + review_path
            self.sequence_index["cases"].append(row)
            self.sequence_audit["cases"].append({"id": case_id, "geometry_fingerprint": row["geometry_fingerprint"],
                                                  "part_instance_count": 2, "scene": record(scene_path, scene),
                                                  "thumbnail": record(thumb_path, thumbnail), "review": record(review_path, review_raw)})
        summary = {"assembly_count": count, "part_instance_count": count * 2, "source_count": 1,
                   "source_generated_trajectory_count": count, "author_manual_count": 0, "local_physics_verified_count": 0}
        self.sequence_index["summary"], self.sequence_audit["summary"] = dict(summary), dict(summary)
        self.refresh_sequence()
        generated = [path for path in self.contents if (path.startswith("reports/assembly-sequences")
                     or path.startswith(CLONE.SEQUENCE_DATA + "/reviews/") or path in (CLONE.SEQUENCE_AUDIT, CLONE.SEQUENCE_CSV))]
        self.sequence_check = {"passed": True, "errors": [], **summary, "files_verified": 3 * count + 4,
                               "generated_bytes_verified": sum(self.files[path]["bytes"] for path in generated),
                               "source_files_verified": 8 * count, "acquired_assembly_count": count,
                               "acquired_source_file_records": 8 * count, "network_downloads": False,
                               "source_scripts_executed": False, "local_physics_verified": False}

    def refresh_sequence(self, csv_contents=None):
        self.contents[CLONE.SEQUENCE_RECEIPT] = encoded(self.sequence_receipt)
        digest = hashlib.sha256(self.contents[CLONE.SEQUENCE_RECEIPT]).hexdigest()
        self.sequence_index["source_receipt_sha256"] = self.sequence_audit["source_receipt_sha256"] = digest
        self.contents[CLONE.SEQUENCE_INDEX] = encoded(self.sequence_index)
        self.contents[CLONE.SEQUENCE_AUDIT] = encoded(self.sequence_audit)
        table = io.StringIO(newline="")
        writer = csv.DictWriter(table, fieldnames=CLONE.SEQUENCE_CSV_FIELDS, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(self.sequence_index["cases"])
        self.contents[CLONE.SEQUENCE_CSV] = table.getvalue().encode() if csv_contents is None else csv_contents
        self.refresh_records()

    def add_ikea(self):
        self.ikea_catalog = {"schema_version": 1, "collection_id": "assembly-sequences-author-manuals",
                             "source": {"repository": "IKEA/IKEA3DAssemblyDataset", "commit": CLONE.IKEA_COMMIT,
                                        "git_tree_sha1": CLONE.IKEA_TREE, "url": "https://github.com/IKEA/IKEA3DAssemblyDataset"},
                             "products": []}
        self.ikea_receipt = {"schema_version": 1, "collection_id": "assembly-sequences-author-manuals",
                             "source_commit": CLONE.IKEA_COMMIT, "process_kind": "author_manual", "machine_trajectories": False,
                             "distinct_products": 5, "geometry_versions": 6, "products": []}
        self.ikea_audit = {key: self.ikea_receipt[key] for key in (
            "schema_version", "collection_id", "source_commit", "process_kind", "machine_trajectories", "distinct_products", "geometry_versions")}
        self.ikea_audit.update({"factory_execution_validated": False, "variants": [],
                                "preview_generation": {"kind": "original_manufacturer_pdf_render", "format": "PNG",
                                                       "file_count": 11, "max_dimension_px": 1500}})
        self.ikea_metadata_paths = {CLONE.IKEA_DATA + "/" + name for name in ("catalog.json", "collection.json", "manual-audit.json")}
        self.record_overrides = getattr(self, "record_overrides", {})
        self.record_overrides[CLONE.IKEA_ARCHIVE_ONLY["archive_path"]] = {"sha256": CLONE.IKEA_ARCHIVE_ONLY["archive_sha256"]}
        catalog_products, receipt_products = {}, {}
        for (product_id, variant_id), (basename, document, preview_name, pages) in CLONE.IKEA_VARIANTS.items():
            if product_id not in catalog_products:
                catalog_products[product_id] = {"id": product_id, "variants": []}
                receipt_products[product_id] = {"id": product_id, "variants": []}
            prefix = CLONE.IKEA_DATA + "/originals/" + product_id + "/" + variant_id + "/"
            files, planned_files = [], []
            for role, name in (("obj_archive", basename + ".zip"), ("author_manual_pdf", document + ".pdf")):
                path = prefix + name
                data = ("fixture source " + product_id + " " + variant_id + " " + role).encode()
                self.contents[path] = data
                metadata = {"role": role, "source_path": "Dataset/" + basename + "/" + name,
                            "download_url": "https://raw.githubusercontent.com/IKEA/IKEA3DAssemblyDataset/" + CLONE.IKEA_COMMIT + "/" + name,
                            "bytes": len(data), "git_blob_sha1": hashlib.sha1(data).hexdigest()}
                planned_files.append(metadata)
                files.append({**metadata, "local_path": path.removeprefix(CLONE.IKEA_DATA + "/"),
                              "sha256": self.record_overrides.get(path, {}).get("sha256", hashlib.sha256(data).hexdigest()),
                              "status": "verified", "origin": "publisher_original_file"})
            model_path = prefix + "obj/" + basename + ".obj"
            model_bytes = ("fixture model " + product_id + " " + variant_id).encode()
            member = {"archive_member": basename + ".obj", "relative_path": basename + ".obj",
                      "local_path": model_path.removeprefix(CLONE.IKEA_DATA + "/"),
                      "bytes": len(model_bytes), "sha256": hashlib.sha256(model_bytes).hexdigest(), "crc32": "12345678",
                      "crc_verified": True, "source_commit": CLONE.IKEA_COMMIT, "source_url": files[0]["download_url"],
                      "parent_archive_sha256": files[0]["sha256"], "origin": "publisher_obj_in_verified_archive"}
            if model_path == CLONE.IKEA_ARCHIVE_ONLY["path"]:
                member.update({key: CLONE.IKEA_ARCHIVE_ONLY[key] for key in ("archive_member", "bytes", "sha256", "crc32")})
            else:
                self.contents[model_path] = model_bytes
            catalog_products[product_id]["variants"].append({"id": variant_id, "manual_document": document, "files": planned_files})
            receipt_products[product_id]["variants"].append({"id": variant_id, "manual_document": document,
                                                            "status": "verified_geometry_and_author_manual", "files": files,
                                                            "obj_members": [member]})
            manual_path = prefix + document + ".pdf"
            detail = {"product_id": product_id, "variant_id": variant_id,
                      "manual": {**record(manual_path, self.contents[manual_path]), "document": document,
                                 "pdf_page_count": max(pages)},
                      "model": {"path": model_path, "bytes": member["bytes"], "sha256": member["sha256"]}, "previews": []}
            for page in pages:
                path = "reports/assembly-author-manuals/previews/" + preview_name + f"-manual-p{page:03d}.png"
                data = ("fixture author PNG " + preview_name + " " + str(page)).encode()
                self.contents[path] = data
                detail["previews"].append({**record(path, data), "pdf_page_number": page,
                                           "pdf_sha256": detail["manual"]["sha256"], "role": "assembly_diagram"})
            self.ikea_audit["variants"].append(detail)
        self.ikea_catalog["products"] = list(catalog_products.values())
        self.ikea_receipt["products"] = list(receipt_products.values())
        self.refresh_ikea()
        self.ikea_check = {"passed": True, "errors": [], "source_commit": CLONE.IKEA_COMMIT,
                           "distinct_products": 5, "geometry_versions": 6, "source_files_verified": 12,
                           "archive_obj_members_verified": 6, "expanded_obj_files_verified": 5,
                           "archive_only_originals_absent": 1, "archive_preserved_originals": 1,
                           "network_downloads": False, "source_scripts_executed": False,
                           "source_files_modified": False, "factory_execution_validated": False}

    def refresh_ikea(self):
        catalog_path, receipt_path, audit_path = [CLONE.IKEA_DATA + "/" + name for name in ("catalog.json", "collection.json", "manual-audit.json")]
        self.contents[catalog_path] = encoded(self.ikea_catalog)
        self.ikea_receipt["catalog_sha256"] = hashlib.sha256(self.contents[catalog_path]).hexdigest()
        self.contents[receipt_path] = encoded(self.ikea_receipt)
        self.ikea_audit["source_collection_path"] = receipt_path
        self.ikea_audit["source_collection_sha256"] = hashlib.sha256(self.contents[receipt_path]).hexdigest()
        self.contents[audit_path] = encoded(self.ikea_audit)
        self.refresh_records()


class SnapshotResourceTests(CloneUnitTest):
    def setUp(self):
        super().setUp()
        self.relative = "reports/fixture.json"
        self.data = encoded({"schema_version": 1, "fixture": "bounded metadata"})
        self.target = self.root / self.relative
        self.target.parent.mkdir()
        self.target.write_bytes(self.data)
        self.files = {self.relative: record(self.relative, self.data)}

    def test_metadata_read_is_bound_to_regular_snapshot_bytes(self):
        self.assertEqual(CLONE.read_snapshot(self.root, self.files, self.relative), self.data)
        self.assertEqual(CLONE.read_snapshot_json(self.root, self.files, self.relative)["fixture"], "bounded metadata")
        self.target.write_bytes(self.data + b"changed")
        with self.assertRaises(CLONE.CloneVerificationError):
            CLONE.read_snapshot(self.root, self.files, self.relative)

    def test_noncanonical_paths_invalid_records_and_large_metadata_are_rejected(self):
        for path in ("/outside.json", "../outside.json", "reports/../fixture.json", "reports//fixture.json",
                     "reports/%2e%2e/outside.json", "reports/fixture.json?x=1", "reports/fixture.json#x",
                     "reports\\fixture.json", "reports/a:b.json", "reports/\x01.json", "reports/\x7f.json"):
            with self.subTest(path=path), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.snapshot_record({path: record(path, self.data)}, path)
        original = dict(self.files[self.relative])
        for field, value in (("path", "README.md"), ("bytes", True), ("bytes", -1), ("bytes", 0),
                             ("bytes", CLONE.JSON_BUDGET + 1), ("sha256", "x" * 64), ("sha256", "A" * 64)):
            self.files[self.relative] = {**original, field: value}
            with self.subTest(field=field), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.read_snapshot_json(self.root, self.files, self.relative)

    def test_hash_duplicate_keys_nonfinite_and_boolean_schema_are_not_valid_json_contracts(self):
        for data in (b'{"schema_version":1,"schema_version":1}', b'{"schema_version":1,"value":NaN}',
                     b'{"schema_version":1,"value":1e999}', b'{"schema_version":true}', b"[]", b"\xff"):
            self.target.write_bytes(data)
            self.files[self.relative] = record(self.relative, data)
            with self.subTest(data=data), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.read_snapshot_json(self.root, self.files, self.relative)
        self.target.write_bytes(self.data)
        self.files[self.relative] = {**record(self.relative, self.data), "sha256": "a" * 64}
        with self.assertRaises(CLONE.CloneVerificationError):
            CLONE.read_snapshot_json(self.root, self.files, self.relative)

    def test_symlink_leaf_and_ancestor_never_read_external_bytes(self):
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside) / "fixture.json"
            external.write_bytes(self.data)
            self.target.unlink()
            self.target.symlink_to(external)
            with self.assertRaises(CLONE.CloneVerificationError):
                CLONE.read_snapshot_json(self.root, self.files, self.relative)
            self.target.unlink()
            self.target.parent.rmdir()
            self.target.parent.symlink_to(Path(outside), target_is_directory=True)
            with self.assertRaises(CLONE.CloneVerificationError):
                CLONE.read_snapshot_json(self.root, self.files, self.relative)


class SequenceResourceTests(CloneFixtureTest):
    def setUp(self):
        super().setUp()
        self.add_sequence()
        self.materialize(self.root)

    def rewrite(self):
        self.refresh_sequence()
        self.materialize(self.root)

    def test_500_distinct_cases_have_complete_case_bound_resources_and_counts(self):
        resources = CLONE.sequence_resources(self.root, self.files)
        self.assertEqual(resources["assembly_count"], 500)
        self.assertEqual(resources["part_instance_count"], 1000)
        self.assertEqual(resources["source_generated_trajectory_count"], 500)
        self.assertEqual(resources["author_manual_count"], 0)
        self.assertEqual(resources["local_physics_verified_count"], 0)
        self.assertEqual([len(resources[key]) for key in ("scenes", "thumbnails", "reviews")], [500, 500, 500])
        self.assertEqual(len(resources["sample_media"]), 9)
        self.assertEqual(len(resources["sample_originals"]), 24)
        CLONE.validate_sequence_check(self.sequence_check, resources)

    def test_every_required_and_case_resource_must_be_in_the_snapshot(self):
        original = dict(self.files)
        audit_case = self.sequence_audit["cases"][0]
        required = [CLONE.SEQUENCE_PAGE, CLONE.SEQUENCE_INDEX, CLONE.SEQUENCE_RECEIPT, CLONE.SEQUENCE_AUDIT, CLONE.SEQUENCE_CSV]
        required += [audit_case[role]["path"] for role in ("scene", "thumbnail", "review")]
        required += [CLONE.SEQUENCE_DATA + "/" + item["path"] for item in self.sequence_receipt["cases"][0]["files"]]
        for path in required:
            self.files = {key: item for key, item in original.items() if key != path}
            with self.subTest(path=path), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.sequence_resources(self.root, self.files)

    def test_less_than_500_duplicate_case_or_source_ids_and_duplicate_geometry_fail(self):
        original_index, original_receipt, original_audit = [json.loads(encoded(value)) for value in (
            self.sequence_index, self.sequence_receipt, self.sequence_audit)]
        for kind in ("499", "duplicate-case", "duplicate-source", "duplicate-acquired", "unsafe-source", "duplicate-geometry"):
            self.sequence_index, self.sequence_receipt, self.sequence_audit = [json.loads(encoded(value)) for value in (
                original_index, original_receipt, original_audit)]
            rows, sources = self.sequence_index["cases"], self.sequence_receipt["cases"]
            if kind == "499":
                rows.pop()
                self.sequence_audit["cases"].pop()
            elif kind == "duplicate-case":
                rows[1]["id"] = rows[0]["id"]
            elif kind == "duplicate-source":
                rows[1]["source_id"] = rows[0]["source_id"]
            elif kind == "duplicate-acquired":
                sources[1]["id"] = sources[0]["id"]
            elif kind == "unsafe-source":
                sources[0]["source_id"] = "../../outside"
            else:
                rows[1]["geometry_fingerprint"] = rows[0]["geometry_fingerprint"]
            self.rewrite()
            with self.subTest(kind=kind), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.sequence_resources(self.root, self.files)

    def test_counts_and_process_labels_cannot_overstate_coverage_or_certification(self):
        original = json.loads(encoded(self.sequence_index))
        for field, value in (("part_instance_count", True), ("part_instance_count", 3),
                             ("independent_part_file_count", 1), ("distinct_part_definition_count", 2),
                             ("format", "STEP"), ("source_dataset", "Author assemblies"),
                             ("source_url", "https://untrusted.example"), ("sequence_kind", "author_manual"),
                             ("local_physics_verified", True)):
            self.sequence_index = json.loads(encoded(original))
            self.sequence_index["cases"][0][field] = value
            self.rewrite()
            with self.subTest(field=field), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.sequence_resources(self.root, self.files)
        for field in original["summary"]:
            self.sequence_index = json.loads(encoded(original))
            self.sequence_index["summary"][field] += 1
            self.rewrite()
            with self.subTest(summary=field), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.sequence_resources(self.root, self.files)

    def test_case_media_original_json_and_part_urls_reject_escape_and_cross_case(self):
        original = json.loads(encoded(self.sequence_index))
        changes = [(field, original["cases"][1][field]) for field in (
            "scene_url", "thumbnail_url", "manifest_url", "order_url", "motions_url", "manual_url")]
        changes += [("scene_url", value) for value in ("../../README.md", "/reports/scene.json.gz",
                    "https://untrusted.example/scene.json.gz", "assembly-sequences/scenes/%2e%2e/x.json.gz",
                    original["cases"][0]["scene_url"] + "?changed=1", "assembly-sequences\\scenes\\x.json.gz")]
        for field, value in changes:
            self.sequence_index = json.loads(encoded(original))
            self.sequence_index["cases"][0][field] = value
            self.rewrite()
            with self.subTest(field=field, value=value), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.sequence_resources(self.root, self.files)
        for field, value in (("id", "1"), ("url", original["cases"][1]["parts"][0]["url"]),
                             ("url", "../../private.obj"), ("label", "unsafe\x00label")):
            self.sequence_index = json.loads(encoded(original))
            self.sequence_index["cases"][0]["parts"][0][field] = value
            self.rewrite()
            with self.subTest(part_field=field), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.sequence_resources(self.root, self.files)

    def test_audit_records_scene_metadata_and_source_files_require_exact_bytes_hash_paths(self):
        original_index, original_audit, original_receipt = [json.loads(encoded(value)) for value in (
            self.sequence_index, self.sequence_audit, self.sequence_receipt)]
        for field, value in (("scene_bytes", 1), ("scene_bytes", True), ("scene_sha256", "a" * 64),
                             ("scene_content_sha256", "invalid"), ("scene_uncompressed_bytes", True)):
            self.sequence_index = json.loads(encoded(original_index))
            self.sequence_index["cases"][0][field] = value
            self.rewrite()
            with self.subTest(field=field), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.sequence_resources(self.root, self.files)
        self.sequence_index = json.loads(encoded(original_index))
        for role in ("scene", "thumbnail", "review"):
            for field, value in (("path", original_audit["cases"][1][role]["path"]), ("bytes", True), ("sha256", "a" * 64)):
                self.sequence_audit = json.loads(encoded(original_audit))
                self.sequence_audit["cases"][0][role][field] = value
                self.rewrite()
                with self.subTest(role=role, field=field), self.assertRaises(CLONE.CloneVerificationError):
                    CLONE.sequence_resources(self.root, self.files)
        self.sequence_audit = json.loads(encoded(original_audit))
        for field, value in (("path", original_receipt["cases"][1]["files"][0]["path"]), ("bytes", 1), ("sha256", "a" * 64)):
            self.sequence_receipt = json.loads(encoded(original_receipt))
            self.sequence_receipt["cases"][0]["files"][0][field] = value
            self.rewrite()
            with self.subTest(source_field=field), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.sequence_resources(self.root, self.files)

    def test_csv_and_receipt_audit_bindings_are_independent_from_the_index(self):
        original = self.contents[CLONE.SEQUENCE_CSV]
        changed = original.replace(b"ab-0,0,AssemblyBench v1", b"ab-0,999,AssemblyBench v1", 1)
        self.refresh_sequence(csv_contents=changed)
        self.materialize(self.root)
        with self.assertRaises(CLONE.CloneVerificationError):
            CLONE.sequence_resources(self.root, self.files)
        self.refresh_sequence()
        self.sequence_audit["source_receipt_sha256"] = "a" * 64
        self.contents[CLONE.SEQUENCE_AUDIT] = encoded(self.sequence_audit)
        self.refresh_records()
        self.materialize(self.root)
        with self.assertRaises(CLONE.CloneVerificationError):
            CLONE.sequence_resources(self.root, self.files)

    def test_acquisition_exclusions_cannot_duplicate_or_hide_missing_cases(self):
        original = json.loads(encoded(self.sequence_audit))
        for exclusions in ([{"id": "ab-0"}], [{"id": "ab-missing"}], [{"id": "ab-missing"}, {"id": "ab-missing"}]):
            self.sequence_audit = json.loads(encoded(original))
            self.sequence_audit["excluded_invalid"] = exclusions
            self.rewrite()
            with self.subTest(exclusions=exclusions), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.sequence_resources(self.root, self.files)


class IkeaResourceTests(CloneFixtureTest):
    def setUp(self):
        super().setUp()
        self.add_ikea()
        self.materialize(self.root)

    def rewrite(self):
        self.refresh_ikea()
        self.materialize(self.root)

    def test_five_products_six_variants_twelve_sources_eleven_original_pdf_previews(self):
        resources = CLONE.ikea_resources(self.root, self.files)
        self.assertEqual((resources["distinct_products"], resources["geometry_versions"]), (5, 6))
        self.assertEqual(len(resources["previews"]), 11)
        self.assertEqual(len(resources["originals"]), 17)
        self.assertEqual(resources["archive_only"], [CLONE.IKEA_ARCHIVE_ONLY["path"]])
        CLONE.validate_ikea_check(self.ikea_check, resources)

    def test_every_source_pdf_zip_small_obj_preview_and_audit_must_be_versioned(self):
        original = dict(self.files)
        resources = CLONE.ikea_resources(self.root, self.files)
        for path in resources["required"] + resources["originals"] + resources["previews"]:
            self.files = {key: item for key, item in original.items() if key != path}
            with self.subTest(path=path), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.ikea_resources(self.root, self.files)

    def test_duplicate_product_variant_and_incorrect_counts_source_or_process_are_rejected(self):
        original_catalog, original_receipt, original_audit = [json.loads(encoded(value)) for value in (
            self.ikea_catalog, self.ikea_receipt, self.ikea_audit)]
        for kind in ("duplicate-product", "duplicate-variant", "wrong-products", "wrong-versions", "wrong-source",
                     "wrong-tree", "machine-trajectory", "factory-approval"):
            self.ikea_catalog, self.ikea_receipt, self.ikea_audit = [json.loads(encoded(value)) for value in (
                original_catalog, original_receipt, original_audit)]
            if kind == "duplicate-product":
                self.ikea_receipt["products"][1]["id"] = self.ikea_receipt["products"][0]["id"]
            elif kind == "duplicate-variant":
                self.ikea_audit["variants"][1] = dict(self.ikea_audit["variants"][0])
            elif kind == "wrong-products":
                self.ikea_audit["distinct_products"] = 6
            elif kind == "wrong-versions":
                self.ikea_receipt["geometry_versions"] = True
            elif kind == "wrong-source":
                self.ikea_catalog["source"]["commit"] = "a" * 40
            elif kind == "wrong-tree":
                self.ikea_catalog["source"]["git_tree_sha1"] = "a" * 40
            elif kind == "machine-trajectory":
                self.ikea_audit["machine_trajectories"] = True
            else:
                self.ikea_audit["factory_execution_validated"] = True
            self.rewrite()
            with self.subTest(kind=kind), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.ikea_resources(self.root, self.files)

    def test_preview_and_model_audit_reject_wrong_pdf_page_hash_bytes_and_cross_version(self):
        original = json.loads(encoded(self.ikea_audit))
        changes = (("preview", "path", original["variants"][1]["previews"][0]["path"]),
                   ("preview", "path", "reports/assembly-author-manuals/previews/%2e%2e/private.png"),
                   ("preview", "pdf_page_number", 2), ("preview", "pdf_page_number", True),
                   ("preview", "pdf_sha256", original["variants"][1]["manual"]["sha256"]),
                   ("preview", "bytes", 1), ("preview", "sha256", "a" * 64),
                   ("manual", "path", original["variants"][1]["manual"]["path"]),
                   ("manual", "document", "AA-unrelated"), ("model", "path", original["variants"][1]["model"]["path"]),
                   ("model", "bytes", True), ("model", "sha256", "a" * 64))
        for kind, field, value in changes:
            self.ikea_audit = json.loads(encoded(original))
            target = self.ikea_audit["variants"][0]
            target = target["previews"][0] if kind == "preview" else target[kind]
            target[field] = value
            self.rewrite()
            with self.subTest(kind=kind, field=field), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.ikea_resources(self.root, self.files)

    def test_archive_only_exception_is_exact_and_requires_all_integrity_and_parent_fields(self):
        original = json.loads(encoded(self.ikea_receipt))
        for field, value in (("archive_member", "different.obj"), ("local_path", "originals/other/large.obj"),
                             ("bytes", CLONE.IKEA_ARCHIVE_ONLY["bytes"] + 1), ("bytes", True),
                             ("sha256", "a" * 64), ("crc32", "00000000"), ("crc_verified", False),
                             ("parent_archive_sha256", "a" * 64), ("source_commit", "a" * 40),
                             ("origin", "locally_generated")):
            self.ikea_receipt = json.loads(encoded(original))
            product = next(row for row in self.ikea_receipt["products"] if row["id"] == "eket-00333947")
            product["variants"][0]["obj_members"][0][field] = value
            self.rewrite()
            with self.subTest(field=field), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.ikea_resources(self.root, self.files)

    def test_archive_exception_cannot_be_used_without_independent_success_and_complete_counts(self):
        resources = CLONE.ikea_resources(self.root, self.files)
        for value in (None, {"passed": True, "errors": []}, {**self.ikea_check, "passed": 1},
                      {**self.ikea_check, "errors": ["failed ZIP"]}, {**self.ikea_check, "source_files_verified": 11},
                      {**self.ikea_check, "archive_obj_members_verified": 5},
                      {**self.ikea_check, "expanded_obj_files_verified": 4},
                      {**self.ikea_check, "source_files_modified": True}):
            with self.subTest(value=value), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.validate_ikea_check(value, resources)

    def test_other_missing_objs_even_large_or_duplicate_receipts_have_no_exception(self):
        path = next(item for item in self.files if item.startswith(CLONE.IKEA_DATA) and item.endswith(".obj"))
        del self.files[path]
        with self.assertRaises(CLONE.CloneVerificationError):
            CLONE.ikea_resources(self.root, self.files)


class IndustrialResourceTests(CloneFixtureTest):
    def setUp(self):
        super().setUp()
        self.add_industrial_review()
        self.materialize(self.root)

    def rewrite_review(self):
        self.refresh_industrial_review()
        self.materialize(self.root)

    def test_five_cases_bind_to_exactly_seven_fixed_mesh_paths(self):
        self.assertEqual(CLONE.industrial_resources(self.root, self.files), INDUSTRIAL_RESOURCES)
        self.industrial_review["cases"].reverse()
        self.industrial_review["cases"][-1]["meshes"].reverse()
        self.rewrite_review()
        self.assertEqual(CLONE.industrial_resources(self.root, self.files), INDUSTRIAL_RESOURCES)

    def test_page_review_step_and_every_mesh_must_be_present_in_snapshot(self):
        original = dict(self.files)
        for relative in INDUSTRIAL_RESOURCES:
            self.files = {path: item for path, item in original.items() if path != relative}
            with self.subTest(relative=relative), self.assertRaises(CLONE.CloneVerificationError) as error:
                CLONE.industrial_resources(self.root, self.files)
            self.assertIn(relative, str(error.exception))

    def test_resource_snapshot_records_require_matching_paths_integer_bytes_and_hashes(self):
        original = dict(self.files[INDUSTRIAL_REVIEW])
        for field, value in (("path", "README.md"), ("bytes", True), ("bytes", -1),
                             ("sha256", "x" * 64), ("sha256", "A" * 64), ("sha256", None)):
            self.files[INDUSTRIAL_REVIEW] = {**original, field: value}
            with self.subTest(field=field, value=value), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.industrial_resources(self.root, self.files)

    def test_unreadable_or_invalid_review_json_cannot_pass(self):
        review_path = self.root / INDUSTRIAL_REVIEW
        for content in (b"not JSON", b"\xff"):
            review_path.write_bytes(content)
            with self.subTest(content=content), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.industrial_resources(self.root, self.files)
        review_path.unlink()
        with self.assertRaises(CLONE.CloneVerificationError):
            CLONE.industrial_resources(self.root, self.files)

    def test_unsupported_review_schema_and_invalid_case_shapes_fail_closed(self):
        original = json.loads(encoded(self.industrial_review))
        values = [[], None, {}, {**original, "schema_version": True}, {**original, "schema_version": 2},
                  {**original, "generator": "untrusted.generator"}, {**original, "cases": {}},
                  {**original, "cases": [None]}]
        for value in values:
            self.industrial_review = value
            self.rewrite_review()
            with self.subTest(value=value), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.industrial_resources(self.root, self.files)

    def test_duplicate_missing_unknown_and_nonstring_case_ids_are_rejected(self):
        original = json.loads(encoded(self.industrial_review))
        for kind in ("missing", "extra", "duplicate", "unknown", "nonstring"):
            self.industrial_review = json.loads(encoded(original))
            cases = self.industrial_review["cases"]
            if kind == "missing":
                cases.pop()
            elif kind == "extra":
                cases.append({"id": "S06", "meshes": []})
            else:
                cases[1]["id"] = cases[0]["id"] if kind == "duplicate" else "S99" if kind == "unknown" else []
            self.rewrite_review()
            with self.subTest(kind=kind), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.industrial_resources(self.root, self.files)

    def test_missing_extra_duplicate_cross_case_and_invalid_mesh_ids_are_rejected(self):
        original = json.loads(encoded(self.industrial_review))
        for kind in ("missing", "extra", "duplicate", "cross-case", "unknown", "nonstring", "not-list", "not-object"):
            self.industrial_review = json.loads(encoded(original))
            case = self.industrial_review["cases"][0]
            meshes = case["meshes"]
            if kind == "missing":
                meshes.pop()
            elif kind == "extra":
                meshes.append(dict(meshes[0]))
            elif kind == "not-list":
                case["meshes"] = {}
            elif kind == "not-object":
                meshes[0] = None
            else:
                meshes[1]["id"] = {"duplicate": "s01-asm", "cross-case": "s02",
                                    "unknown": "unlisted", "nonstring": []}[kind]
            self.rewrite_review()
            with self.subTest(kind=kind), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.industrial_resources(self.root, self.files)

    def test_escaping_absolute_encoded_and_cross_mesh_references_are_rejected(self):
        original = json.loads(encoded(self.industrial_review))
        bad_values = (("path", "../README.md"), ("path", "/tmp/outside.json"),
                      ("path", "reports/industrial-samples/meshes/s01-ks.json"),
                      ("path", "reports/industrial-samples/meshes/../meshes/s01-asm.json"),
                      ("url", "../../README.md"), ("url", "https://untrusted.example/s01-asm.json"),
                      ("url", "/reports/industrial-samples/meshes/s01-asm.json"),
                      ("url", "industrial-samples/meshes/%2e%2e/review.json"),
                      ("url", "industrial-samples/meshes/s01-ks.json"),
                      ("url", "industrial-samples/meshes/s01-asm.json?changed=1"),
                      ("url", "industrial-samples\\meshes\\s01-asm.json"))
        for field, value in bad_values:
            self.industrial_review = json.loads(encoded(original))
            self.industrial_review["cases"][0]["meshes"][0][field] = value
            self.rewrite_review()
            with self.subTest(field=field, value=value), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.industrial_resources(self.root, self.files)

    def test_mesh_byte_and_hash_metadata_must_match_snapshot_records(self):
        original = json.loads(encoded(self.industrial_review))
        size = original["cases"][0]["meshes"][0]["bytes"]
        for field, value in (("bytes", size + 1), ("bytes", True), ("bytes", None),
                             ("sha256", "a" * 64), ("sha256", None)):
            self.industrial_review = json.loads(encoded(original))
            self.industrial_review["cases"][0]["meshes"][0][field] = value
            self.rewrite_review()
            with self.subTest(field=field, value=value), self.assertRaises(CLONE.CloneVerificationError):
                CLONE.industrial_resources(self.root, self.files)

    def test_asset_reference_strings_never_choose_a_local_file_to_read(self):
        self.industrial_review["cases"][0]["meshes"][0]["path"] = "/outside/private.json"
        reads = []

        def fixed_review_reader(path, encoding):
            reads.append(path)
            self.assertEqual(path, self.root / INDUSTRIAL_REVIEW)
            self.assertEqual(encoding, "utf-8")
            return encoded(self.industrial_review).decode("utf-8")

        with patch.object(CLONE.Path, "read_text", autospec=True, side_effect=fixed_review_reader):
            with self.assertRaises(CLONE.CloneVerificationError):
                CLONE.industrial_resources(self.root, self.files)
        self.assertEqual(reads, [self.root / INDUSTRIAL_REVIEW])


class TemporaryHTTPTests(CloneFixtureTest):
    def setUp(self):
        super().setUp()
        self.materialize(self.root)
        self.process = Mock(pid=424242)
        self.process.poll.return_value = None
        self.process.wait.return_value = 0
        self.http_calls = []

    def ready_connection(self, instance="unit-instance", pid="424242"):
        response = Mock(status=302)
        response.getheader.side_effect = {"X-CADLearn-Instance": instance, "X-CADLearn-Pid": pid,
                                        "Location": "/reports/cad-atlas.html"}.get
        connection = Mock()
        connection.getresponse.return_value = response
        return connection

    def fake_request(self, port, path, expected, record_value=None, method="GET", host=None, **kwargs):
        self.assertEqual(port, 34343)
        self.assertEqual(kwargs.get("instance"), "unit-instance")
        self.assertEqual(kwargs.get("pid"), self.process.pid)
        if path.endswith(".html") and expected == 200:
            self.assertEqual(kwargs.get("content_type"), "text/html")
        if path.endswith(".mp4") and expected == 200:
            self.assertEqual(kwargs.get("content_type"), "video/mp4")
        if path.endswith(".jpg") and expected == 200:
            self.assertEqual(kwargs.get("content_type"), "image/jpeg")
        self.http_calls.append((path, method, record_value, kwargs))
        result = {"status": expected, "content_type": kwargs.get("content_type")}
        if record_value is not None and method == "GET":
            result["sha256"] = record_value["sha256"]
        return result

    def invoke(self, *, connection=None, request_handler=None, popen_error=None, ikea_check=None):
        with patch.object(CLONE, "free_port", return_value=34343), \
             patch.object(CLONE.uuid, "uuid4", return_value=SimpleNamespace(hex="unit-instance")), \
             patch.object(CLONE.subprocess, "Popen", side_effect=popen_error, return_value=self.process) as popen, \
             patch.object(CLONE.http.client, "HTTPConnection", return_value=connection or self.ready_connection()), \
             patch.object(CLONE, "request", side_effect=request_handler or self.fake_request), \
             patch.object(CLONE.time, "sleep"):
            result = CLONE.verify_http(self.root, {"PATH": "/fixture/bin"}, self.files, ikea_check=ikea_check)
        command = popen.call_args.args[0]
        self.assertIn("-I", command)
        self.assertIn("-S", command)
        self.assertIn("34343", command)
        self.assertNotIn("8877", command)
        self.assertEqual(popen.call_args.kwargs["cwd"], self.root)
        return result

    def test_ten_distinct_cases_bind_headers_media_hashes_and_original_gets(self):
        result = self.invoke()
        self.assertEqual((result["scene_count"], result["video_count"]), (10, 10))
        self.assertEqual(result["path_and_host_guards"], "passed")
        self.assertTrue(any(path == "/" + self.restored_path and method == "GET"
                            for path, method, _, _ in self.http_calls))
        self.assertTrue(any(path.startswith("/datasets/assemblies-public-10/originals/") and method == "GET"
                            for path, method, _, _ in self.http_calls))
        self.process.terminate.assert_called_once_with()
        self.process.wait.assert_called_once_with(timeout=10)
        self.process.kill.assert_not_called()

    def test_private_hydraulic_page_and_its_mesh_and_evidence_are_served_when_versioned(self):
        for path in ("reports/hydraulic-cylinder.html", "reports/hydraulic-cylinder/review.json",
                     "datasets/local-hydraulic-cylinder/originals/assets/render/assembly.glb"):
            content = b"private local review fixture " + path.encode()
            self.contents[path] = content
            self.files[path] = record(path, content)
        result = self.invoke()
        self.assertIn("reports/hydraulic-cylinder.html", result["pages"])
        for path in ("/reports/hydraulic-cylinder/review.json",
                     "/datasets/local-hydraulic-cylinder/originals/assets/render/assembly.glb"):
            self.assertTrue(any(request_path == path and method == "GET" and expected == self.files[path[1:]]
                                for request_path, method, expected, _ in self.http_calls))
        self.assertEqual(result["scene_count"], 10)
        self.assertEqual(result["video_count"], 10)

    def test_industrial_page_step_evidence_and_seven_meshes_get_snapshot_hash_and_mime_checks(self):
        self.add_industrial_review()
        self.materialize(self.root)
        result = self.invoke()
        self.assertIn(INDUSTRIAL_PAGE, result["pages"])
        self.assertEqual((result["industrial_case_count"], result["industrial_mesh_count"]), (5, 7))
        for relative in INDUSTRIAL_RESOURCES:
            matches = [(method, item, kwargs) for path, method, item, kwargs in self.http_calls if path == "/" + relative]
            self.assertEqual(len(matches), 1)
            method, item, kwargs = matches[0]
            self.assertEqual(method, "GET")
            self.assertEqual(item, self.files[relative])
            self.assertEqual(kwargs["content_type"], "text/html" if relative == INDUSTRIAL_PAGE else "application/json")
        self.assertEqual((result["scene_count"], result["video_count"]), (10, 10))
        self.process.terminate.assert_called_once_with()

    def test_industrial_reference_failure_stops_only_our_child_before_any_industrial_get(self):
        self.add_industrial_review()
        self.industrial_review["cases"][0]["meshes"][0]["url"] = "../../README.md"
        self.refresh_industrial_review()
        self.materialize(self.root)
        with self.assertRaises(CLONE.CloneVerificationError):
            self.invoke()
        self.assertFalse(any("industrial-samples" in path for path, _, _, _ in self.http_calls))
        self.process.terminate.assert_called_once_with()
        self.process.kill.assert_not_called()

    def test_sequence_500_scenes_thumbnails_reviews_and_all_originals_receive_bound_head_checks(self):
        self.add_sequence()
        self.materialize(self.root)
        result = self.invoke()
        self.assertEqual((result["scene_count"], result["video_count"]), (10, 10))
        self.assertEqual((result["sequence_assembly_count"], result["sequence_scene_count"], result["sequence_thumbnail_count"]), (500, 500, 500))
        self.assertEqual(result["sequence_part_instance_count"], 1000)
        self.assertEqual(len(result["sequence_media_gets_verified"]), 9)
        self.assertEqual(len(result["sequence_original_gets_verified"]), 24)
        for case in self.sequence_audit["cases"]:
            for role in ("scene", "thumbnail", "review"):
                relative = case[role]["path"]
                calls = [(method, item) for path, method, item, _ in self.http_calls if path == "/" + relative and method == "HEAD"]
                self.assertEqual(calls, [("HEAD", self.files[relative])])
        original_paths = [path for path in self.files if path.startswith("datasets/") and "/originals/" in path]
        self.assertEqual(result["original_download_paths"], len(original_paths))
        for path in original_paths:
            self.assertTrue(any(request_path == "/" + path and method == "HEAD" and item == self.files[path]
                                for request_path, method, item, _ in self.http_calls))
        for item in result["sequence_media_gets_verified"] + result["sequence_original_gets_verified"]:
            self.assertTrue(any(path == "/" + item["path"] and method == "GET" and expected == self.files[item["path"]]
                                for path, method, expected, _ in self.http_calls))
        self.process.terminate.assert_called_once_with()

    def test_sequence_get_failure_still_stops_only_the_temporary_child(self):
        self.add_sequence()
        self.materialize(self.root)

        def failing_scene(port, path, expected, item=None, method="GET", host=None, **kwargs):
            if path.startswith("/reports/assembly-sequences/scenes/") and method == "GET":
                raise CLONE.CloneVerificationError("scene HTTP hash differs")
            return self.fake_request(port, path, expected, item, method, host, **kwargs)

        with self.assertRaises(CLONE.CloneVerificationError):
            self.invoke(request_handler=failing_scene)
        self.process.terminate.assert_called_once_with()
        self.process.kill.assert_not_called()

    def test_any_partial_sequence_or_ikea_artifact_enables_a_fail_closed_branch(self):
        original = dict(self.files)
        artifacts = (CLONE.SEQUENCE_PAGE, CLONE.SEQUENCE_INDEX, CLONE.SEQUENCE_RECEIPT, CLONE.SEQUENCE_CSV,
                     "reports/assembly-sequences/scenes/ab-0-fake.json.gz",
                     CLONE.SEQUENCE_DATA + "/originals/ab-0/order.json",
                     CLONE.IKEA_DATA + "/catalog.json", "reports/assembly-author-manuals/previews/fake.png")
        for relative in artifacts:
            self.files = {**original, relative: record(relative, b"partial publication")}
            self.http_calls = []
            self.process.reset_mock()
            with self.subTest(relative=relative), self.assertRaises(CLONE.CloneVerificationError):
                self.invoke()
            self.process.terminate.assert_called_once_with()
            self.assertFalse(any("/assembly-sequences" in path or "/assembly-author-manuals" in path
                                 for path, _, _, _ in self.http_calls))

    def test_unrecorded_partial_collection_directory_is_not_silently_skipped(self):
        (self.root / CLONE.SEQUENCE_DATA).mkdir(parents=True)
        with self.assertRaises(CLONE.CloneVerificationError):
            self.invoke()
        self.process.terminate.assert_called_once_with()

    def test_ikea_original_pdf_previews_and_zip_preservation_do_not_increase_old_scene_counts(self):
        self.add_ikea()
        self.materialize(self.root)
        result = self.invoke(ikea_check=self.ikea_check)
        self.assertEqual((result["scene_count"], result["video_count"]), (10, 10))
        self.assertEqual((result["ikea_author_product_count"], result["ikea_author_geometry_version_count"], result["ikea_author_preview_count"]), (5, 6, 11))
        resources = CLONE.ikea_resources(self.root, self.files)
        for relative in resources["previews"]:
            matches = [(method, item, kwargs) for path, method, item, kwargs in self.http_calls if path == "/" + relative]
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0][0], "GET")
            self.assertEqual(matches[0][1], self.files[relative])
            self.assertEqual(matches[0][2]["content_type"], "image/png")
        for relative in resources["originals"]:
            self.assertTrue(any(path == "/" + relative and method == "HEAD" and item == self.files[relative]
                                for path, method, item, _ in self.http_calls))
        self.assertEqual(result["ikea_archive_only_original_paths"], [CLONE.IKEA_ARCHIVE_ONLY["path"]])
        self.assertFalse(any(path == "/" + CLONE.IKEA_ARCHIVE_ONLY["path"] for path, _, _, _ in self.http_calls))
        self.assertTrue(any(path == "/" + CLONE.IKEA_ARCHIVE_ONLY["archive_path"] and method == "GET"
                            for path, method, _, _ in self.http_calls))
        self.assertEqual(len(result["ikea_original_gets_verified"]), 7)
        self.process.terminate.assert_called_once_with()

    def test_ikea_http_requires_independent_checker_success_before_any_author_get(self):
        self.add_ikea()
        self.materialize(self.root)
        with self.assertRaises(CLONE.CloneVerificationError):
            self.invoke()
        self.assertFalse(any("/assembly-sequences-author-manuals/" in path or "/assembly-author-manuals/" in path
                             for path, _, _, _ in self.http_calls))
        self.process.terminate.assert_called_once_with()

    def test_even_the_pinned_large_obj_gets_head_checked_if_it_is_versioned(self):
        self.add_ikea()
        self.materialize(self.root)
        relative = CLONE.IKEA_ARCHIVE_ONLY["path"]
        self.files[relative] = {key: CLONE.IKEA_ARCHIVE_ONLY[key] for key in ("path", "bytes", "sha256")}
        proof = {**self.ikea_check, "expanded_obj_files_verified": 6, "archive_only_originals_absent": 0}
        result = self.invoke(ikea_check=proof)
        self.assertEqual(result["ikea_archive_only_original_paths"], [])
        self.assertTrue(any(path == "/" + relative and method == "HEAD" and item == self.files[relative]
                            for path, method, item, _ in self.http_calls))
        self.process.terminate.assert_called_once_with()

    def test_no_broad_obj_size_or_missing_original_exception_is_used_for_other_datasets(self):
        relative = "datasets/unrelated/originals/other-large.obj"
        self.files[relative] = {"path": relative, "bytes": CLONE.IKEA_ARCHIVE_ONLY["bytes"], "sha256": "a" * 64}
        attempted = []

        def missing_original(port, path, expected, item=None, method="GET", host=None, **kwargs):
            if path == "/" + relative:
                attempted.append((method, item))
                raise CLONE.CloneVerificationError("HTTP HEAD original: 404, expected 200")
            return self.fake_request(port, path, expected, item, method, host, **kwargs)

        with self.assertRaises(CLONE.CloneVerificationError):
            self.invoke(request_handler=missing_original)
        self.assertEqual(attempted, [("HEAD", self.files[relative])])
        self.process.terminate.assert_called_once_with()

    def test_request_failure_still_terminates_only_our_child(self):
        with self.assertRaises(CLONE.CloneVerificationError):
            self.invoke(request_handler=Mock(side_effect=CLONE.CloneVerificationError("failed HTTP bytes")))
        self.process.terminate.assert_called_once_with()
        self.process.wait.assert_called_once_with(timeout=10)
        self.process.kill.assert_not_called()

    def test_startup_exit_does_not_signal_an_already_exited_child(self):
        self.process.poll.return_value = 7
        with self.assertRaises(CLONE.CloneVerificationError):
            self.invoke()
        self.process.terminate.assert_not_called()
        self.process.kill.assert_not_called()

    def test_missing_readiness_identity_times_out_and_cleans_our_child(self):
        with self.assertRaises(CLONE.CloneVerificationError):
            self.invoke(connection=self.ready_connection(instance="different-instance"))
        self.process.terminate.assert_called_once_with()
        self.process.wait.assert_called_once_with(timeout=10)
        self.assertFalse(self.http_calls)

    def test_readiness_pid_must_match_the_child_we_created(self):
        with self.assertRaises(CLONE.CloneVerificationError):
            self.invoke(connection=self.ready_connection(pid="999999"))
        self.process.terminate.assert_called_once_with()
        self.assertFalse(self.http_calls)

    def test_cleanup_timeout_kills_only_the_same_child_object(self):
        self.process.wait.side_effect = [subprocess.TimeoutExpired("own-child", 10), 0]
        self.invoke()
        self.process.terminate.assert_called_once_with()
        self.process.kill.assert_called_once_with()
        self.assertEqual([call.kwargs["timeout"] for call in self.process.wait.call_args_list], [10, 5])

    def test_popen_failure_has_no_process_to_signal(self):
        with self.assertRaises(OSError):
            self.invoke(popen_error=OSError("could not start fixture child"))
        self.process.terminate.assert_not_called()
        self.process.kill.assert_not_called()

    def test_duplicate_case_ids_and_cross_case_urls_cannot_count_as_ten(self):
        original = [dict(case) for case in self.cases]
        for kind in ("duplicate-id", "duplicate-scene", "duplicate-video", "wrong-case-poster"):
            cases = [dict(case) for case in original]
            if kind == "duplicate-id":
                cases[1]["id"] = cases[0]["id"]
            elif kind == "wrong-case-poster":
                cases[1]["poster_url"] = cases[0]["poster_url"]
            else:
                field = "scene_url" if kind == "duplicate-scene" else "video_url"
                cases[1][field] = cases[0][field]
            (self.root / "reports/assembly-motion/index.json").write_bytes(encoded({"cases": cases}))
            with self.subTest(kind=kind), self.assertRaises(CLONE.CloneVerificationError):
                self.invoke()


class CloneWorkflowTests(CloneFixtureTest):
    def setUp(self):
        super().setUp()
        (self.root / ".git").mkdir()
        self.status = ""
        self.source_head = "a" * 40
        self.clone_head = self.source_head
        self.checkout = None
        self.commands = []
        self.command_timeouts = []
        self.sequence_run_error = None
        self.ikea_run_error = None
        self.inherited = None
        self.alternates = False
        self.prepared = {"status": "ok", "errors": [], "restored": 1, "verified": 0,
                         "files": [{**record(self.restored_path, self.restored_bytes), "status": "restored"}]}
        self.snapshot = {"status": "ok", "passed": True, "errors": [], "git_verified": True,
                         "direct_file_count": len(self.manifest["files"]), "tracked_file_count": len(self.manifest["files"]) + 1,
                         "restored_file_count": 1, "files_verified": len(self.manifest["files"]), "restored_files_verified": 1}
        self.doctor = {"passed": True, "errors": [], "profile": "site"}
        self.research_doctor = {"passed": True, "errors": [], "profile": "rebuild"}
        self.industrial_check = {"passed": True, "errors": [], "fixture": "industrial check"}

    def fake_run(self, command, cwd, environment, timeout=180):
        parts = list(map(str, command))
        self.commands.append((parts, Path(cwd), dict(environment)))
        self.command_timeouts.append((parts, timeout))
        if parts[0] == "git":
            if "status" in parts:
                return self.status
            if "rev-parse" in parts:
                if "--show-toplevel" in parts:
                    return str(cwd) + "\n"
                return (self.source_head if Path(cwd) == self.root else self.clone_head) + "\n"
            if "clone" in parts:
                self.checkout = Path(parts[-1])
                self.checkout.mkdir()
                (self.checkout / ".git/objects/info").mkdir(parents=True)
                self.materialize(self.checkout)
                if self.inherited:
                    (self.checkout / self.inherited).mkdir()
                if self.alternates:
                    (self.checkout / ".git/objects/info/alternates").write_text("/outside/objects\n")
                return "cloned committed fixture\n"
        if "tools/prepare_site.py" in parts:
            target = Path(cwd) / self.restored_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.restored_bytes)
            return json.dumps(self.prepared)
        if "tools/check_repository.py" in parts:
            self.assertIn("--require-git", parts)
            return json.dumps(self.snapshot)
        if "tools/doctor.py" in parts:
            return json.dumps(self.research_doctor if "rebuild" in parts else self.doctor)
        if "tools/build_industrial_review.py" in parts:
            self.assertIn("--check", parts)
            return json.dumps(self.industrial_check)
        if "tools/build_assembly_sequences.py" in parts:
            if self.sequence_run_error is not None:
                raise self.sequence_run_error
            return json.dumps(self.sequence_check)
        if "tools/check_ikea_evidence.py" in parts:
            if self.ikea_run_error is not None:
                raise self.ikea_run_error
            return json.dumps(self.ikea_check)
        if parts[0] == "make":
            return "Mocked research checks passed\n"
        raise AssertionError("Unmocked command: " + repr(parts))

    def invoke(self, research_python=None):
        with patch.object(CLONE, "run_checked", side_effect=self.fake_run), \
             patch.object(CLONE, "verify_http", return_value={"scene_count": 10, "video_count": 10}) as http:
            result = CLONE.verify_clone(self.root, research_python)
        return result, http

    def refresh_snapshot_counts(self):
        self.snapshot.update({"direct_file_count": len(self.manifest["files"]),
                              "tracked_file_count": len(self.manifest["files"]) + 1,
                              "files_verified": len(self.manifest["files"])})

    def research_launcher(self):
        binary = self.root.parent / "base-python"
        binary.write_bytes(b"fixture interpreter, never execute")
        binary.chmod(0o755)
        launcher = self.root.parent / "research-venv/bin/python"
        launcher.parent.mkdir(parents=True)
        (launcher.parent.parent / "pyvenv.cfg").write_text("home = fixture-base-python\n")
        launcher.symlink_to(binary)
        return launcher, binary

    def assert_research_launcher_preserved(self, result, launcher):
        self.assertTrue(result["passed"])
        self.assertEqual(result["research_checks"]["interpreter"], str(launcher))
        research = [(command, cwd, environment) for command, cwd, environment in self.commands
                    if "tools/doctor.py" in command and "rebuild" in command]
        self.assertEqual(len(research), 1)
        command, cwd, _ = research[0]
        self.assertEqual(command[0], str(launcher))
        self.assertIn("-I", command)
        self.assertNotIn("-S", command)
        self.assertEqual(cwd, self.checkout)
        builds = [(command, cwd, environment) for command, cwd, environment in self.commands
                  if command[0] == "make"]
        self.assertEqual(len(builds), 1)
        command, cwd, environment = builds[0]
        self.assertIn("PYTHON=" + str(launcher), command)
        self.assertEqual(cwd, self.checkout)
        self.assertEqual(environment["CADLEARN_REAL_ASSET_SMOKE"], "1")
        self.assertFalse(self.checkout.exists())

    def test_research_venv_python_symlink_preserves_launcher_for_doctor_make_and_receipt(self):
        launcher, binary = self.research_launcher()
        self.assertTrue(launcher.is_symlink())
        self.assertEqual(launcher.resolve(), binary)
        result, _ = self.invoke(launcher)
        self.assert_research_launcher_preserved(result, launcher)
        research_commands = [command for command, _, _ in self.commands if command[0] != "git"]
        self.assertFalse(any(command[0] == str(binary) or "PYTHON=" + str(binary) in command
                             for command in research_commands))

    def test_relative_research_venv_python_is_made_absolute_without_resolving_the_symlink(self):
        launcher, _ = self.research_launcher()
        relative = launcher.relative_to(self.root.parent)
        with patch.object(CLONE.os, "getcwd", return_value=str(self.root.parent)):
            result, _ = self.invoke(relative)
        self.assert_research_launcher_preserved(result, launcher)

    def test_invalid_or_nonexecutable_research_interpreter_fails_before_any_clone_commands(self):
        missing = self.root.parent / "missing-python"
        directory = self.root.parent / "not-a-python-file"
        directory.mkdir()
        nonexecutable = self.root.parent / "nonexecutable-python"
        nonexecutable.write_bytes(b"fixture, never execute")
        nonexecutable.chmod(0o600)
        broken = self.root.parent / "broken-python"
        broken.symlink_to(missing)
        nonexecutable_link = self.root.parent / "nonexecutable-python-link"
        nonexecutable_link.symlink_to(nonexecutable)
        for interpreter in (missing, directory, nonexecutable, broken, nonexecutable_link):
            self.commands = []
            with self.subTest(interpreter=interpreter), self.assertRaises(CLONE.CloneVerificationError):
                self.invoke(interpreter)
            self.assertEqual(self.commands, [])
            self.assertIsNone(self.checkout)

    def test_committed_clean_clone_verifies_prepare_manifest_and_no_inherited_runtime(self):
        (self.root / ".venv").mkdir()
        (self.root / ".local").mkdir()
        result, http = self.invoke()
        self.assertTrue(result["passed"])
        self.assertEqual(result["source_commit"], result["clone_commit"])
        self.assertFalse(result["network_downloads"])
        self.assertFalse(result["inherited_venv_or_cache"])
        self.assertFalse(self.checkout.exists())
        clone_command = next(command for command, _, _ in self.commands if "clone" in command)
        self.assertIn("--no-hardlinks", clone_command)
        self.assertIn("--dissociate", clone_command)
        for command, cwd, _ in self.commands:
            if "tools/prepare_site.py" in command or "tools/check_repository.py" in command or "tools/doctor.py" in command:
                self.assertEqual(cwd, self.checkout)
                self.assertIn("-I", command)
                self.assertIn("-S", command)
        http.assert_called_once()
        self.assertNotIn("industrial_sample_review", result)
        self.assertFalse(any("tools/build_industrial_review.py" in command for command, _, _ in self.commands))
        self.assertNotIn("assembly_sequence_collection", result)
        self.assertNotIn("ikea_author_manuals", result)
        self.assertFalse(any("tools/build_assembly_sequences.py" in command or "tools/check_ikea_evidence.py" in command
                             for command, _, _ in self.commands))

    def test_versioned_industrial_review_runs_read_only_check_with_isolated_stdlib_python(self):
        self.add_industrial_review()
        self.snapshot.update({"direct_file_count": len(self.manifest["files"]),
                              "tracked_file_count": len(self.manifest["files"]) + 1,
                              "files_verified": len(self.manifest["files"])})
        result, _ = self.invoke()
        self.assertEqual(result["industrial_sample_review"], self.industrial_check)
        checks = [(command, cwd, environment) for command, cwd, environment in self.commands
                  if "tools/build_industrial_review.py" in command]
        self.assertEqual(len(checks), 1)
        command, cwd, environment = checks[0]
        self.assertEqual(command, [CLONE.sys.executable, "-I", "-S", "-B", "tools/build_industrial_review.py", "--check"])
        self.assertEqual(cwd, self.checkout)
        self.assertNotIn("CADLEARN_REAL_ASSET_SMOKE", environment)
        self.assertFalse(self.checkout.exists())

    def test_industrial_check_failed_json_is_not_a_successful_clone_even_with_zero_exit(self):
        self.add_industrial_review()
        self.snapshot.update({"direct_file_count": len(self.manifest["files"]),
                              "tracked_file_count": len(self.manifest["files"]) + 1,
                              "files_verified": len(self.manifest["files"])})
        for check in ({"passed": False, "errors": []}, {"passed": 1, "errors": []},
                      {"passed": True, "errors": ["fixture failure"]}):
            self.industrial_check = check
            with self.subTest(check=check), self.assertRaises(CLONE.CloneVerificationError):
                self.invoke()
            self.assertFalse(self.checkout.exists())

    def test_sequence_checker_is_isolated_read_only_minimum_500_and_600_seconds_before_http(self):
        self.add_sequence()
        self.refresh_snapshot_counts()
        result, http = self.invoke()
        self.assertEqual(result["assembly_sequence_collection"], self.sequence_check)
        checks = [(command, cwd, environment) for command, cwd, environment in self.commands
                  if "tools/build_assembly_sequences.py" in command]
        self.assertEqual(len(checks), 1)
        command, cwd, environment = checks[0]
        self.assertEqual(command, [CLONE.sys.executable, "-I", "-S", "-B", "tools/build_assembly_sequences.py",
                                   "--check", "--minimum", "500", "--progress"])
        self.assertEqual(cwd, self.checkout)
        self.assertEqual(next(timeout for parts, timeout in self.command_timeouts if parts == command), 600)
        self.assertNotIn("CADLEARN_REAL_ASSET_SMOKE", environment)
        self.assertNotIn("PYTHONPATH", environment)
        self.assertEqual(result["http"], {"scene_count": 10, "video_count": 10})
        self.assertIsNone(http.call_args.kwargs["ikea_check"])
        self.assertFalse(self.checkout.exists())

    def test_sequence_checker_requires_exact_success_counts_and_read_only_boundary(self):
        self.add_sequence()
        self.refresh_snapshot_counts()
        original = dict(self.sequence_check)
        invalid = [{"passed": True, "errors": []}, {**original, "passed": False}, {**original, "passed": 1},
                   {**original, "errors": ["invalid source"]}, {**original, "assembly_count": 499},
                   {**original, "source_count": 2}, {**original, "part_instance_count": True},
                   {**original, "files_verified": original["files_verified"] - 1},
                   {**original, "source_files_verified": original["source_files_verified"] - 1},
                   {**original, "acquired_source_file_records": original["acquired_source_file_records"] - 1},
                   {**original, "generated_bytes_verified": original["generated_bytes_verified"] - 1},
                   {**original, "network_downloads": True}, {**original, "source_scripts_executed": True},
                   {**original, "local_physics_verified": True}]
        for value in invalid:
            self.sequence_check = value
            with self.subTest(value=value), self.assertRaises(CLONE.CloneVerificationError):
                self.invoke()
            self.assertFalse(self.checkout.exists())

    def test_sequence_checker_timeout_removes_checkout_and_never_starts_http(self):
        self.add_sequence()
        self.refresh_snapshot_counts()
        self.sequence_run_error = subprocess.TimeoutExpired("sequence checker", 600)
        with patch.object(CLONE, "run_checked", side_effect=self.fake_run), patch.object(CLONE, "verify_http") as http:
            with self.assertRaises(subprocess.TimeoutExpired):
                CLONE.verify_clone(self.root)
        http.assert_not_called()
        self.assertFalse(self.checkout.exists())

    def test_ikea_checker_runs_independently_with_isolated_python_and_passes_archive_proof_to_http(self):
        self.add_ikea()
        self.refresh_snapshot_counts()
        result, http = self.invoke()
        self.assertEqual(result["ikea_author_manuals"], self.ikea_check)
        self.assertNotIn("assembly_sequence_collection", result)
        checks = [(command, cwd, environment) for command, cwd, environment in self.commands if "tools/check_ikea_evidence.py" in command]
        self.assertEqual(len(checks), 1)
        command, cwd, environment = checks[0]
        self.assertEqual(command, [CLONE.sys.executable, "-I", "-S", "-B", "tools/check_ikea_evidence.py"])
        self.assertEqual(cwd, self.checkout)
        self.assertEqual(next(timeout for parts, timeout in self.command_timeouts if parts == command), 300)
        self.assertEqual(http.call_args.kwargs["ikea_check"], self.ikea_check)
        self.assertNotIn("CADLEARN_REAL_ASSET_SMOKE", environment)
        self.assertFalse(self.checkout.exists())

    def test_both_new_branches_run_without_replacing_old_scene_counts(self):
        self.add_sequence()
        self.add_ikea()
        self.refresh_snapshot_counts()
        result, _ = self.invoke()
        self.assertEqual(result["assembly_sequence_collection"], self.sequence_check)
        self.assertEqual(result["ikea_author_manuals"], self.ikea_check)
        self.assertEqual(result["http"], {"scene_count": 10, "video_count": 10})

    def test_ikea_checker_failed_or_incomplete_proof_and_timeout_remove_checkout(self):
        self.add_ikea()
        self.refresh_snapshot_counts()
        original = dict(self.ikea_check)
        for value in ({**original, "passed": False}, {**original, "passed": 1}, {**original, "errors": ["broken archive"]},
                      {**original, "geometry_versions": 5}, {**original, "source_files_verified": 11},
                      {**original, "archive_obj_members_verified": 5}, {**original, "archive_only_originals_absent": 0},
                      {**original, "archive_preserved_originals": 0}, {**original, "source_files_modified": True}):
            self.ikea_check = value
            with self.subTest(value=value), self.assertRaises(CLONE.CloneVerificationError):
                self.invoke()
            self.assertFalse(self.checkout.exists())
        self.ikea_run_error = subprocess.TimeoutExpired("IKEA checker", 300)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.invoke()
        self.assertFalse(self.checkout.exists())

    def test_partial_new_publication_fails_before_checker_or_http_startup(self):
        self.contents[CLONE.SEQUENCE_PAGE] = b"partial source-trajectory page"
        self.refresh_records()
        self.refresh_snapshot_counts()
        with patch.object(CLONE, "run_checked", side_effect=self.fake_run), patch.object(CLONE, "verify_http") as http:
            with self.assertRaises(CLONE.CloneVerificationError):
                CLONE.verify_clone(self.root)
        http.assert_not_called()
        self.assertFalse(any("tools/build_assembly_sequences.py" in command for command, _, _ in self.commands))
        self.assertFalse(self.checkout.exists())

    def test_dirty_source_is_rejected_before_a_clone_or_service_is_created(self):
        self.status = " M README.md\n"
        with self.assertRaises(CLONE.CloneVerificationError):
            self.invoke()
        self.assertFalse(any("clone" in command for command, _, _ in self.commands))
        self.assertIsNone(self.checkout)

    def test_uncommitted_untracked_source_is_also_rejected(self):
        self.status = "?? new-data.json\n"
        with self.assertRaises(CLONE.CloneVerificationError):
            self.invoke()
        self.assertIsNone(self.checkout)

    def test_changed_head_inherited_state_or_borrowed_objects_fail_closed(self):
        for failure in ("head", ".venv", ".local", "alternates"):
            self.clone_head = "b" * 40 if failure == "head" else self.source_head
            self.inherited = failure if failure in {".venv", ".local"} else None
            self.alternates = failure == "alternates"
            with self.subTest(failure=failure), self.assertRaises(CLONE.CloneVerificationError):
                self.invoke()
            self.assertFalse(self.checkout.exists())

    def test_zero_exit_failed_prepare_snapshot_or_doctor_json_cannot_pass(self):
        prepared, snapshot, doctor = dict(self.prepared), dict(self.snapshot), dict(self.doctor)
        for stage in ("prepare", "snapshot", "doctor"):
            self.prepared, self.snapshot, self.doctor = dict(prepared), dict(snapshot), dict(doctor)
            if stage == "prepare":
                self.prepared["status"] = "failed"
            elif stage == "snapshot":
                self.snapshot["passed"] = False
            else:
                self.doctor["passed"] = False
            with self.subTest(stage=stage), self.assertRaises(CLONE.CloneVerificationError):
                self.invoke()
            self.assertFalse(self.checkout.exists())

    def test_snapshot_must_confirm_git_and_complete_record_counts(self):
        original = dict(self.snapshot)
        for key, value in (("git_verified", False), ("files_verified", 0), ("restored_files_verified", 0),
                           ("restored_files_verified", True), ("restored_file_count", True),
                           ("files_verified", float(original["files_verified"]))):
            self.snapshot = {**original, key: value}
            with self.subTest(key=key), self.assertRaises(CLONE.CloneVerificationError):
                self.invoke()
            self.assertFalse(self.checkout.exists())

    def test_preparation_counters_are_integers_not_boolean_success_flags(self):
        self.prepared["restored"] = True
        with self.assertRaises(CLONE.CloneVerificationError):
            self.invoke()
        self.assertFalse(self.checkout.exists())


class CloneReceiptAndDoctorTests(CloneUnitTest):
    def test_receipt_defaults_to_ignored_local_json_and_can_replace_own_receipt(self):
        value = {"passed": True, "errors": [], "generator": CLONE.GENERATOR}
        CLONE.write_receipt(self.root, None, value)
        target = self.root / ".local/clone-validation.json"
        self.assertEqual(json.loads(target.read_text()), value)
        revised = {"passed": False, "errors": ["fixture failure"], "generator": CLONE.GENERATOR}
        CLONE.write_receipt(self.root, target, revised)
        self.assertEqual(json.loads(target.read_text()), revised)

    def test_receipt_cannot_overwrite_versioned_site_manifest_or_external_files(self):
        (self.root / "datasets").mkdir()
        target = self.root / CLONE.MANIFEST
        target.write_bytes(b"must keep snapshot manifest")
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside) / "receipt.json"
            external.write_bytes(b"must keep external file")
            for requested in (target, external, self.root / ".local/clone-receipt.html",
                              self.root / ".local/../datasets/site-snapshot.json"):
                with self.subTest(requested=requested), self.assertRaises((ValueError, OSError)):
                    CLONE.write_receipt(self.root, requested, {"passed": True, "errors": []})
            self.assertEqual(external.read_bytes(), b"must keep external file")
        self.assertEqual(target.read_bytes(), b"must keep snapshot manifest")

    def test_receipt_rejects_symlink_leaf_and_ignored_directory(self):
        local = self.root / ".local"
        local.mkdir()
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside) / "receipt.json"
            external.write_bytes(b"must not follow symlink")
            alias = local / "clone-receipt.json"
            alias.symlink_to(external)
            with self.assertRaises((ValueError, OSError)):
                CLONE.write_receipt(self.root, alias, {"passed": True, "errors": []})
            self.assertEqual(external.read_bytes(), b"must not follow symlink")
            alias.unlink()
            local.rmdir()
            local.symlink_to(Path(outside), target_is_directory=True)
            with self.assertRaises((ValueError, OSError)):
                CLONE.write_receipt(self.root, None, {"passed": True, "errors": []})
            self.assertEqual(external.read_bytes(), b"must not follow symlink")

    def test_receipt_does_not_overwrite_an_unrelated_local_json(self):
        local = self.root / ".local"
        local.mkdir()
        target = local / "clone-user-notes.json"
        target.write_bytes(b'{"user":"keep these notes"}')
        with self.assertRaises(ValueError):
            CLONE.write_receipt(self.root, target, {"passed": True, "errors": [], "generator": CLONE.GENERATOR})
        self.assertEqual(target.read_bytes(), b'{"user":"keep these notes"}')

    def test_cli_serializes_verification_failure_without_running_real_git(self):
        output = io.StringIO()
        with patch.object(CLONE, "verify_clone", side_effect=CLONE.CloneVerificationError("dirty source")), \
             redirect_stdout(output):
            status = CLONE.main(["--source", str(self.root)])
        self.assertEqual(status, 1)
        result = json.loads(output.getvalue())
        self.assertFalse(result["passed"])
        self.assertIn("dirty source", str(result["errors"]))
        self.assertEqual(json.loads((self.root / ".local/clone-validation.json").read_text()), result)

    def test_receipt_write_error_is_a_json_nonzero_result_not_a_traceback(self):
        output = io.StringIO()
        with patch.object(CLONE, "verify_clone", return_value={"passed": True, "errors": []}), \
             patch.object(CLONE, "write_receipt", side_effect=OSError("cannot write fixture receipt")), \
             redirect_stdout(output):
            status = CLONE.main(["--source", str(self.root)])
        self.assertEqual(status, 1)
        result = json.loads(output.getvalue())
        self.assertFalse(result["passed"])
        self.assertIn("cannot write fixture receipt", str(result["errors"]))

    def test_site_doctor_rejects_symlink_ancestors_not_just_the_leaf(self):
        with tempfile.TemporaryDirectory() as outside:
            external = Path(outside) / "reports"
            external.mkdir()
            (external / "cad-atlas.html").write_bytes(b"outside snapshot")
            (self.root / "reports").symlink_to(external, target_is_directory=True)
            self.assertFalse(DOCTOR.safe_site_file(self.root, "reports/cad-atlas.html"))

    def test_site_doctor_accepts_only_regular_local_files(self):
        report = self.root / "reports/cad-atlas.html"
        report.parent.mkdir()
        report.write_bytes(b"local snapshot")
        self.assertTrue(DOCTOR.safe_site_file(self.root, "reports/cad-atlas.html"))
        self.assertFalse(DOCTOR.safe_site_file(self.root, "reports"))
        self.assertFalse(DOCTOR.safe_site_file(self.root, "reports/missing.html"))


if __name__ == "__main__":
    unittest.main()
