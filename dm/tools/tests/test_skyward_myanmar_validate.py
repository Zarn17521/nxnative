import importlib.util
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / "skyward_myanmar_validate.py"
SPEC = importlib.util.spec_from_file_location("skyward_myanmar_validate", MODULE)
VALIDATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VALIDATOR)

class TranslationValidatorTests(unittest.TestCase):
    def setUp(self):
        self.source = [{"source_file":"US/Test.msbt","string_index":2,"labels":["HELLO"],
                        "source_text":"Hello ⟦CTRL:0:3:0000⟧world⟦CTRL:0:3:ffff⟧","raw_hex":"0011"}]
        self.good = [{"source_file":"US/Test.msbt","string_index":2,"labels":["HELLO"],
                      "source_text":self.source[0]["source_text"],"raw_hex":"0011",
                      "translation_text":"မင်္ဂလာပါ ⟦CTRL:0:3:0000⟧ကမ္ဘာ⟦CTRL:0:3:ffff⟧"}]
    def test_valid_translation(self):
        self.assertTrue(VALIDATOR.validate(self.source, self.good)["passed"])
    def test_control_tag_change_fails(self):
        report = VALIDATOR.validate(self.source, [dict(self.good[0], translation_text="မင်္ဂလာပါ")])
        self.assertFalse(report["passed"])
        self.assertIn("control_tags_changed", {e["code"] for e in report["errors"]})
    def test_label_change_fails(self):
        self.assertFalse(VALIDATOR.validate(self.source, [dict(self.good[0], labels=["OTHER"])])["passed"])
    def test_missing_record_fails(self):
        self.assertEqual(VALIDATOR.validate(self.source, [])["missing_records"], 1)
    def test_untranslated_can_be_warning(self):
        report = VALIDATOR.validate(self.source, [dict(self.good[0], translation_text="")], allow_untranslated=True)
        self.assertTrue(report["passed"])
        self.assertEqual(report["warning_count"], 1)

if __name__ == "__main__": unittest.main()
