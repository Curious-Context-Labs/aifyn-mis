# -*- coding: utf-8 -*-
"""P1-7: the owner's name comes from data/owner_settings.json ("owner_names"), default none; "Master Code" still works.
Run:  python _tests/test_owner_settings.py"""
import json, os, shutil, sys, tempfile, time, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ops


class TestOwnerSettings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="own_")
        self.ops = ops.Ops(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_default_no_owner_name(self):
        self.assertFalse(self.ops.is_owner_person("Owner Person", ""))
        self.assertTrue(self.ops.is_owner_person("Anyone", "Master Code"))       # note rule unchanged
        self.assertTrue(self.ops.is_owner_person("Anyone", "  master   code "))

    def test_names_from_settings_file(self):
        self.ops.save({"owner_names": ["Owner  Person"]})
        self.assertTrue(self.ops.is_owner_person(" owner person ", ""))
        self.assertFalse(self.ops.is_owner_person("Asha Rao", "CFO"))
        self.assertEqual(self.ops.who({"channel": "telegram", "person_id": 1},
                                      people={1: ("Owner Person", "")}), "Owner")
        time.sleep(0.05)
        self.ops.save({"owner_names": []})
        os.utime(self.ops.path, (time.time() + 5, time.time() + 5))   # make sure the change is seen
        self.assertFalse(self.ops.is_owner_person("Owner Person", ""))

    def test_example_file_matches(self):
        ex = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                         "data", "owner_settings.example.json"), encoding="utf-8"))
        self.assertIsInstance(ex.get("owner_names"), list)


if __name__ == "__main__":
    unittest.main()
