from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from gsl.autonomous import parse_design
from gsl.brief import parse_brief
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject


class ContentChecks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.brief = self.root / "check.gslbrief"

    def project(self, **values):
        nodes = "".join(f'text {key} {{at:5mm {5+20*i}mm;size:140mm 15mm;content:"{value}";font-size:12pt;}}'
                        for i, (key, value) in enumerate(values.items()))
        return GSLProject('@version 0.8; document art {size:150mm 100mm; page front {' + nodes + '}}', self.root)

    def rules(self, rule):
        self.brief.write_text('@brief "Content" { size:150mm 100mm; ' + rule + '}')

    def test_calendar_and_modes(self):
        self.rules("proofread:strict;")
        for copy in ("Thu, 29 Feb 2024", "Thursday, February 29, 2024", "Thursday 2024-02-29", "14 September"):
            self.assertTrue(self.project(event=copy).review(brief=self.brief)["passed"], copy)
        for copy in ("31 April 2026", "2025-02-29", "Friday, 29 February 2024", "September 31, 2027"):
            report = self.project(event=copy).review(brief=self.brief)
            self.assertFalse(report["passed"], copy)
            self.assertIn("GSL-COPY-001", [d["code"] for d in report["diagnostics"]])
        self.rules("proofread:warn;")
        report = self.project(date="31 April 2026").review(brief=self.brief)
        self.assertTrue(report["passed"])
        self.assertIn("GSL-COPY-001", [d["code"] for d in report["diagnostics"]])

    def test_discount_and_checked_pdf(self):
        self.rules("verify-discount: was now deal;")
        for original, sale, rate in (("MRP: ₹1,25,000", "INR 100000", "20% OFF"), ("$1.05", "$0.53", "Save 50%")):
            report = self.project(was=original, now=sale, deal=rate).review(brief=self.brief)
            self.assertTrue(report["passed"], report)
        for sale in ("₹79", "USD 80", "unknown", "₹8,0"):
            project = self.project(was="₹100", now=sale, deal="20% OFF")
            fixed, report = project.repair(brief=self.brief)
            self.assertIsNone(fixed)
            self.assertIn("GSL-COPY-002", [d["code"] for d in report["diagnostics"]])
        pdf = self.root / "out.pdf"
        with self.assertRaises(GSLError):
            project.export_pdf(pdf, brief=self.brief)
        self.assertFalse(pdf.exists())

    def test_swapped_copy_and_invalid_rules(self):
        _, _, checks, spec = parse_design('@design "Names" {size:150mm 100mm; headline: a "Alice"; body: b "Bob";}')
        self.assertEqual(spec.proofread, "warn")
        self.brief.write_text(checks)
        report = self.project(a="Bob", b="Alice").review(brief=self.brief)
        self.assertEqual([d["node_id"] for d in report["diagnostics"] if d["code"] == "GSL-COPY-003"], ["a", "b"])
        for rule in ('verify-discount: a a b;', 'proofread: yes;', 'preserve-text: a;', 'proofread:strict;proofread:off;'):
            with self.assertRaises(GSLError):
                parse_brief('@brief "Checks" {size:150mm 100mm;' + rule + '}')
