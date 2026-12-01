import json
from pathlib import Path
import tempfile
import unittest

from cadlearn.report import DEFAULT_LESSON, json_for_html, load_experiment_lessons, mesh_payload, sample_lesson


class ReportDataTests(unittest.TestCase):
    def test_script_breakout_is_escaped_and_roundtrips(self):
        payload = {"code": "</script><script>alert(1)</script>", "note": "中文 & \u2028"}
        encoded = json_for_html(payload)
        self.assertNotIn("</script", encoded.lower())
        self.assertEqual(json.loads(encoded), payload)

    def test_mesh_payload_preserves_geometry_and_bounds(self):
        box = {"min": [0, 0, 0], "max": [1, 1, 0], "size": [1, 1, 0]}
        payload = mesh_payload([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]], box)
        self.assertEqual(payload["vertices"][1], [1, 0, 0])
        self.assertEqual(payload["bounds_mm"], box)

    def test_invalid_or_nonfinite_mesh_is_rejected(self):
        cases = (([[0, 0, 0]], [[0, 1, 2]]), ([[float("nan"), 0, 0]], [[0, 0, 0]]))
        for vertices, triangles in cases:
            with self.assertRaises(ValueError):
                mesh_payload(vertices, triangles, {})


class ReportLessonTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.experiment = Path(self.directory.name)
        self.registry = self.experiment / "lessons.json"

    def write_registry(self, value):
        self.registry.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def test_missing_registry_uses_only_generic_history_notice(self):
        lessons = load_experiment_lessons(self.experiment)
        self.assertEqual(lessons, {})
        self.assertEqual(sample_lesson({"id": "unknown_case", "family": "unknown_family"}, lessons), DEFAULT_LESSON)

    def test_empty_registry_is_allowed(self):
        self.write_registry({})
        self.assertEqual(load_experiment_lessons(self.experiment), {})

    def test_custom_case_text_is_loaded_by_explicit_id(self):
        description = "自定义观察，只描述此案例的证据。"
        self.write_registry({"future_case": description})
        lessons = load_experiment_lessons(self.experiment)
        self.assertEqual(sample_lesson({"id": "future_case"}, lessons), description)

    def test_matching_family_does_not_supply_an_unknown_case_answer(self):
        self.write_registry({"shared_family": "An explicit case, not a family default."})
        source = {"id": "new_case", "family": "shared_family"}
        self.assertEqual(sample_lesson(source, load_experiment_lessons(self.experiment)), DEFAULT_LESSON)

    def test_explicit_source_text_overrides_registry_and_stays_html_safe(self):
        description = "Explicit </script><script> note & text"
        source = {"id": "future_case", "lesson": description}
        self.write_registry({"future_case": "Registry text."})
        result = sample_lesson(source, load_experiment_lessons(self.experiment))
        self.assertEqual(result, description)
        encoded = json_for_html({"lesson": result})
        self.assertNotIn("</script", encoded.lower())
        self.assertEqual(json.loads(encoded)["lesson"], description)

    def test_explicit_source_text_works_without_registry(self):
        source = {"id": "future_case", "lesson": "Custom sample description."}
        self.assertEqual(sample_lesson(source, {}), source["lesson"])

    def test_invalid_source_text_is_not_silently_replaced(self):
        for invalid in (None, 1, [], {}, "", "  "):
            with self.subTest(value=invalid), self.assertRaisesRegex(ValueError, "nonempty text"):
                sample_lesson({"id": "future_case", "lesson": invalid}, {"future_case": "Registry text."})

    def test_malformed_json_is_rejected(self):
        self.registry.write_text('{"unfinished":', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Invalid experiment lesson JSON"):
            load_experiment_lessons(self.experiment)

    def test_non_object_and_invalid_entries_are_rejected(self):
        cases = (None, [], ["description"], {"case": 1}, {"case": {}}, {"case": ""},
                 {"case": "  "}, {"": "description"}, {"  ": "description"})
        for invalid in cases:
            with self.subTest(value=invalid):
                self.write_registry(invalid)
                with self.assertRaises(ValueError):
                    load_experiment_lessons(self.experiment)

    def test_duplicate_case_keys_are_rejected(self):
        self.registry.write_text('{"case":"first","case":"second"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate experiment lesson JSON key"):
            load_experiment_lessons(self.experiment)

    def test_non_utf8_registry_is_rejected(self):
        self.registry.write_bytes(b"\xff")
        with self.assertRaisesRegex(ValueError, "Invalid experiment lesson JSON"):
            load_experiment_lessons(self.experiment)

    def test_registry_directory_is_rejected(self):
        self.registry.mkdir()
        with self.assertRaisesRegex(ValueError, "must be a JSON file"):
            load_experiment_lessons(self.experiment)

    def test_registry_symlink_cannot_escape_experiment(self):
        with tempfile.TemporaryDirectory() as outside:
            target = Path(outside) / "descriptions.json"
            target.write_text('{"case":"outside"}', encoding="utf-8")
            self.registry.symlink_to(target)
            with self.assertRaisesRegex(ValueError, "escapes its root"):
                load_experiment_lessons(self.experiment)


if __name__ == "__main__":
    unittest.main()
