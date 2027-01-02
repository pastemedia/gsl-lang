import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_STORED

from gsl.cli import main
from gsl.diagnostics import GSLError
from gsl.sdk import GSLProject

ART = Path(__file__).resolve().parents[1] / "examples/adaptive"


class Books(unittest.TestCase):
    @patch.dict(os.environ, SOURCE_DATE_EPOCH="1700000000")
    def test_multiple_documents_and_navigation(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "guide.epub"
            self.assertEqual(main(["export", str(ART / "chapters.gsl"), "--chapter", str(ART / "reader.gsl"),
                                   "--format", "epub", "--title", "Coast & lake", "--language", "en",
                                   "--out", str(out)]), 0)
            original = out.read_bytes()
            with ZipFile(out) as book:
                first = book.infolist()[0]
                self.assertEqual((first.filename, first.compress_type), ("mimetype", ZIP_STORED))
                self.assertEqual(book.read(first), b"application/epub+zip")
                files = {name: ET.fromstring(book.read(name)) for name in book.namelist()[1:]}
                self.assertEqual(len(files["book/package.opf"].findall(".//{*}itemref")), 8)
                self.assertEqual(files["book/package.opf"].find(".//{*}title").text, "Coast & lake")
                self.assertIn("Midday", list(files["book/nav.xhtml"].itertext()))
                self.assertEqual(files["book/p5.xhtml"].find(".//{*}a").get("href"), "p7.xhtml")
                self.assertEqual(files["book/p8.xhtml"].findall(".//{*}a")[-1].get("href"), "p7.xhtml")
            project = GSLProject.open(ART / "chapters.gsl")
            project.export_epub(out, chapters=(GSLProject.open(ART / "reader.gsl"),),
                                title="Coast & lake", language="en")
            self.assertEqual(out.read_bytes(), original)

    def test_rejected_export_preserves_previous_book(self):
        project = GSLProject.open(ART / "reader.gsl")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "previous.epub"
            out.write_bytes(b"previous")
            with self.assertRaises(GSLError):
                project.export_epub(out, language="bad tag")
            project.gir.pages[-1].layers[0].nodes[-1].link_page = 9999
            with self.assertRaises(GSLError):
                project.export_epub(out)
            self.assertEqual(out.read_bytes(), b"previous")
