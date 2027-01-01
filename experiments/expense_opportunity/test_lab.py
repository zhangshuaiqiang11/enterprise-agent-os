"""Offline regression tests for the synthetic expense experiment."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import lab


class ExpenseLabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.result = lab.run_lab(cls.root / "first", 20270101)
        cls.db = cls.root / "first" / "expenses.sqlite"
        cls.rows = lab.visible_rows(cls.db, "demo", lab.DEPARTMENTS)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_counts_and_partition_boundaries(self):
        self.assertEqual(self.result["generated_cases"], 840)
        self.assertEqual(self.result["visible_cases"], 720)
        self.assertEqual(self.result["partition_sizes"], dict(train=400, dev=120, test=200))
        with (self.root / "first" / "labels.csv").open(encoding="utf-8-sig") as f:
            import csv
            labels = {r["case_id"]: r["split"] for r in csv.DictReader(f)}
        for row in self.rows:
            split = labels[row["case_id"]]
            start, end = {
                "train": ("2026-01-01", "2026-04-30"),
                "dev": ("2026-05-01", "2026-06-30"),
                "test": ("2026-07-01", "2026-12-31"),
            }[split]
            self.assertTrue(start <= row["submitted"] <= end)

    def test_scope_and_parameterization(self):
        self.assertTrue(all(r["tenant"] == "demo" and r["department"] in lab.DEPARTMENTS
                            for r in self.rows))
        self.assertEqual(len(lab.visible_rows(self.db, "demo", ("法务",))), 40)
        self.assertEqual(len(lab.visible_rows(self.db, "other", lab.DEPARTMENTS)), 80)
        self.assertEqual(lab.visible_rows(self.db, "demo' OR 1=1 --", lab.DEPARTMENTS), [])
        self.assertEqual(lab.visible_rows(self.db, "demo", ()), [])

    def test_labels_and_future_outcomes_not_predictor_features(self):
        self.assertTrue(all("label" not in r and "split" not in r and "activity" not in r
                            for r in self.rows))
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0], 3360)
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertNotIn("labels", tables)
        self.assertEqual(sum(self.result["process_paths"].values()), 720)

    def test_structured_rules_and_policy_dates(self):
        row = dict(submitted="2026-06-30", valid_from="2026-01-01", valid_to="2026-06-30",
                   cap_cents=60000, amount_cents=60000, duplicate=0, receipt="verified",
                   change_state="no", approval="unknown", note="")
        self.assertEqual(lab.rule_route(row), "standard_review")
        self.assertEqual(lab.rule_route(dict(row, submitted="2026-07-01")), "manual_review")
        self.assertEqual(lab.rule_route(dict(row, amount_cents=60001)), "manual_review")
        self.assertEqual(lab.rule_route(dict(row, amount_cents=60001, approval="unapproved")),
                         "exception_review")
        self.assertEqual(lab.rule_route(dict(row, amount_cents=60001, approval="approved")),
                         "standard_review")
        self.assertEqual(lab.rule_route(dict(row, receipt="missing")), "missing_material")
        self.assertEqual(lab.rule_route(dict(row, duplicate=1, receipt="missing")), "duplicate_review")
        self.assertEqual(lab.rule_route(dict(row, change_state="unknown")), "manual_review")
        self.assertEqual(lab.rule_route(dict(row, valid_from=None)), "manual_review")

    def test_metrics_denominators_and_abstention(self):
        m = lab.evaluate([("standard_review", "manual_review"),
                          ("missing_material", "standard_review"),
                          ("missing_material", "missing_material")])
        self.assertAlmostEqual(m["accuracy"], 1 / 3)
        self.assertEqual(m["unsafe_standard_suggestions"], 1)
        self.assertEqual(m["per_class"]["missing_material"]["precision"], 1)
        self.assertEqual(m["per_class"]["missing_material"]["recall"], 0.5)
        self.assertIsNone(m["per_class"]["duplicate_review"]["precision"])

    def test_unknown_text_and_stress_set(self):
        examples = [("这是训练文本" + str(i), label) for i, label in enumerate(lab.TEXT_LABELS)]
        model = lab.TextModel(examples)
        self.assertEqual(model.predict("", 0), "manual_review")
        self.assertEqual(self.result["challenges"]["metrics"]["model"]["total"], 14)
        self.assertTrue(any(s["model"] != s["truth"] for s in self.result["challenges"]["samples"]))

    def test_repeatable_and_no_overwrite(self):
        second = lab.run_lab(self.root / "second", 20270101)
        self.assertEqual(self.result, second)
        original = (self.root / "first" / "results.json").read_text(encoding="utf-8")
        with self.assertRaises(ValueError):
            lab.run_lab(self.root / "first", 42)
        self.assertEqual(json.loads(original), self.result | {"scope": {
            "tenant": "demo", "departments": list(lab.DEPARTMENTS)}})


if __name__ == "__main__":
    unittest.main()
