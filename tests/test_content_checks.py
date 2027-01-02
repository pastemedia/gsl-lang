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

    def test_approved_syntax(self):
        valid = ['approved-contact: x email "sales+print@example.org";',
                 'approved-contact: x phone "+91 12345-67890";',
                 'approved-contact: x web "https://example.org:8443/t?a=x%20y#menu";',
                 'approved-price: x "MRP: ₹1,25,000";']
        for field in valid:
            _, _, checks, spec = parse_design('@design "Sale" {size:150mm 100mm;'+field+'}')
            self.assertEqual(parse_brief(checks).approved, spec.approved)
        for field in ('approved-price: x "1.00";', 'approved-price: x "USD 1.000";',
                      'approved-contact: x email "a..b@example.org";',
                      'approved-contact: x email "name@-example.org";',
                      'approved-contact: x phone "001 1234567890";',
                      'approved-contact: x phone "+33 123456789012345";',
                      'approved-contact: x phone "+44 20 5555-";',
                      'approved-contact: x web "https://x@example.org";',
                      'approved-contact: x web "https://example.org/%z";',
                      'approved-contact: x web "https://example.org:65536";',
                      'approved-contact: x web "file:///private";',
                      'approved-contact: x price "₹5";', valid[0]+valid[1],
                      valid[0]+'preserve-text: x "different";'):
            with self.subTest(field=field), self.assertRaises(GSLError):
                parse_brief('@brief "Check" {size:150mm 100mm;'+field+'}')

    def test_restore_authoritative_literals_and_link(self):
        self.rules('''approved-contact: site web "https://example.org/shop";
                    approved-contact: mail email "shop@example.org";
                    approved-contact: phone phone "+44 20 7946 0123";
                    approved-price: price "₹1,250";''')
        project = self.project(site="https://example.org/shop", mail="shop@exampl.org",
                               phone="+44 20 7946 0122", price="₹1,205")
        original = project.source
        self.assertEqual(sum(d["code"] == "GSL-COPY-005" for d in
                             project.review(brief=self.brief)["diagnostics"]), 4)
        fixed, report = project.repair(brief=str(self.brief))
        self.assertTrue(report["passed"], report)
        self.assertEqual(project.source, original)
        self.assertEqual({c["kind"] for c in report["attempted_changes"]}, {"email", "phone", "web", "price"})
        self.assertIn('href:"https://example.org/shop"', fixed.source)
        self.assertIn('content:"₹1,250"', fixed.source)
        self.assertIn('content:"shop@example.org"', fixed.source)
        tampered = GSLProject(fixed.source.replace('href:"https://example.org/shop"',
                                                   'href:"https://example.org/other"'), self.root)
        with self.assertRaises(GSLError):
            tampered.export_pdf(self.root/"bad.pdf", brief=self.brief, interactive=True)
        self.assertFalse((self.root/"bad.pdf").exists())
        restored, report = tampered.repair(brief=self.brief)
        self.assertEqual(restored.source, fixed.source)
        self.assertEqual(len(report["attempted_changes"]), 1)

    def test_do_not_guess_or_edit_locked_copy(self):
        self.rules('approved-contact: mail email "desk@example.org";')
        for body in ('layer locked_copy {locked:true;text mail {size:100mm 20mm; content:"old";}}',
                     'text other {size:100mm 20mm; content:"old";}',
                     'text mail {size:14mm 90mm; content:"desk@example.org";}'):
            project = GSLProject('@version 0.8; document art {size:150mm 100mm; page front {'+body+'}}', self.root)
            fixed, report = project.repair(brief=self.brief)
            self.assertIsNone(fixed)
            self.assertEqual(report["attempted_changes"], [])
        self.rules('preserve-text: mail "desk@example.org";')
        fixed, report = self.project(mail="other@example.org").repair(brief=self.brief)
        self.assertIsNone(fixed)

    def test_campaign_press_and_interactive(self):
        from gsl.autonomous import create
        from pypdf import PdfReader
        design = self.root/"shop.gsldesign"
        design.write_text('''@campaign "Store" {
            output: print 148mm 210mm 3mm;
            output: screen 640px 360px;
            headline: title "Visit us";
            approved-contact: site web "https://example.org/shop";
            approved-price: cost "$12";
        }''')
        out = self.root/"proof"
        report = create(design, out)
        self.assertTrue(report["passed"], report)
        self.assertNotIn("interactive", report["outputs"]["screen"])
        folder = out/"print"
        interactive = PdfReader(folder/report["outputs"]["print"]["interactive"])
        annotation, = interactive.pages[0]["/Annots"]
        self.assertEqual(annotation.get_object()["/A"]["/URI"], "https://example.org/shop")
        self.assertFalse(PdfReader(folder/"design.pdf").pages[0].get("/Annots"))
        self.assertIn("fit-text:9pt 1", (folder/"design.gsl").read_text())

    def test_contact_proofreading_only_flags_standalone_addresses(self):
        for mode in ("warn", "strict", "off"):
            self.rules(f"proofread:{mode};")
            for value in ("sales@@example.org", "desk@example", "https:/example.org", "http://bad..org"):
                report = self.project(copy=value).review(brief=self.brief)
                self.assertEqual(report["passed"], mode != "strict")
                self.assertEqual("GSL-COPY-006" in {d["code"] for d in report["diagnostics"]}, mode != "off")
        self.rules("proofread:strict;")
        for value in ("@gallery", "Event @ gallery", "Email us at desk@example.org.", "https://example.org/a?x=1",
                      "desk+sales@example.org", "नमस्ते"):
            report = self.project(copy=value).review(brief=self.brief)
            self.assertNotIn("GSL-COPY-006", [d["code"] for d in report["diagnostics"]])
        project = self.project(site="https://example.org")
        wrong = project.source.replace('content:', 'href:"https://example.org/other";content:')
        fixed, report = GSLProject(wrong, self.root).repair(brief=self.brief)
        self.assertIsNone(fixed)
        self.assertIn("GSL-COPY-006", [d["code"] for d in report["diagnostics"]])

    def test_restored_contact_reflows_without_lowering_minimum(self):
        approved = 'approved-contact: phone phone "+44 20 7946 0123";'
        self.rules(approved+'min-font-size:10pt;')
        original = self.project(phone="old").source.replace("140mm 15mm", "34mm 20mm")
        project = GSLProject(original, self.root)
        fixed, report = project.repair(brief=self.brief, auto_layout=True)
        self.assertTrue(report["passed"], report)
        self.assertIn("fit-text: 10pt 1;", fixed.source)
        self.assertIn('content:"+44 20 7946 0123"', fixed.source)
        self.rules(approved+'min-font-size:12pt;')
        self.assertIsNone(project.repair(brief=self.brief, auto_layout=True)[0])
