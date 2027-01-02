from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from benchmarks.designbench import cases, check_package, contact_sheets, run_case, summary
from gsl.autonomous import parse_design


class DesignBench(unittest.TestCase):
    def test_corpus_and_all_generated_inputs(self):
        suite = list(cases())
        self.assertEqual(len(suite), 1000)
        self.assertEqual(len({c.name for c in suite}), 1000)
        self.assertEqual(len({c.source for c in suite if c.kind == "generated"}), 980)
        for case in suite[20:]:
            items, _, _, spec = parse_design(case.source)
            self.assertEqual(tuple(i.value for i in items), case.copy)
            self.assertEqual((spec.width, spec.height), case.size)

    def test_compare_distinguishes_new_inputs_failures_and_changed_proofs(self):
        rows = [dict(name=name, kind="create", passed=True, input_sha256="a",
                     outputs=[dict(name="", pages=1, layout="split", revision="b", proof_hashes=["c"])])
                for name in ("edited", "bad", "fixed", "different", "unchanged")]
        old = deepcopy(rows)
        old[2].update(passed=False, outputs=[])
        rows[0]["input_sha256"] = "z"
        rows[1].update(passed=False, outputs=[])
        rows[3]["outputs"][0]["proof_hashes"] = ["d"]
        rows[4]["seconds"] = 42
        baseline = summary(old)
        result = summary(rows, baseline)
        self.assertEqual(result["comparison"], dict(changed_input=["edited"], regressed=["bad"],
                                                   recovered=["fixed"], changed_proofs=["different"]))
        self.assertEqual(result["failures"], ["bad"])
        with self.assertRaises(ValueError):
            summary(rows[:1], baseline)

    def test_repair_and_rejection(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            programme, locked = (list(cases())[i] for i in (15, 19))
            rows = [run_case(case, root) for case in (programme, locked)]
            self.assertTrue(all(r["passed"] for r in rows), rows)
            self.assertEqual(rows[0]["edits"], 4)
            self.assertEqual(rows[1]["rejected"], "GSL-AUTO-001")
            self.assertFalse((root/locked.name/"package").exists())
            contact_sheets(rows, root)
            self.assertTrue((root/"sheet-001.png").exists())

    def test_mismatched_delivery_fails(self):
        with TemporaryDirectory() as tmp:
            case = list(cases())[20]
            root = Path(tmp)
            row = run_case(case, root)
            self.assertTrue(row["passed"], row)
            package = root/case.name/"package"
            report = json.loads((package/"report.json").read_text())
            proof = root/case.name/row["outputs"][0]["proof"]
            proof.write_bytes(proof.read_bytes() + b"unexpected")
            with self.assertRaisesRegex(ValueError, "Proof does not match"):
                check_package(case, package, report)
