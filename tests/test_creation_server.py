import asyncio
import base64
import importlib.util
import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from PIL import Image


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra")
class CreationServerTests(unittest.TestCase):
    def test_asset_annotations(self):
        asyncio.run(self.annotate())

    async def annotate(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        with TemporaryDirectory() as folder:
            design = Path(folder)/"event.gsldesign"
            design.write_text('@design "Event" {size:300px 300px; hero: scene "scene.jpg"; headline: title "SHOW";}')
            photo = Path(folder)/"scene.jpg"
            orientation = Image.Exif()
            orientation[274] = 6
            Image.new("RGB", (600, 400), "black").save(photo, exif=orientation)
            params = StdioServerParameters(command=sys.executable, args=[
                "-m", "gsl.mcp_server", str(design), "--create"])
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                info = (await client.call_tool("gsl_design")).structuredContent
                args = {"expected_revision": info["revision"]}
                plan = (await client.call_tool("gsl_image_plan", args)).structuredContent
                self.assertTrue(plan["ready"])
                self.assertEqual(plan["requests"][0]["suggested_pixels"], [300, 300])
                for image_id in ("../event.gsldesign", "scene.jpg", "title"):
                    self.assertTrue((await client.call_tool("gsl_asset", dict(args, image_id=image_id))).isError)
                result = await client.call_tool("gsl_asset", dict(args, image_id="scene"))
                self.assertFalse(result.isError, str(result)[:200])
                asset = json.loads(result.content[0].text)
                self.assertEqual(asset["sha256"], sha256(photo.read_bytes()).hexdigest())
                self.assertEqual(asset["pixels"], [400, 600])
                with Image.open(BytesIO(base64.b64decode(result.content[1].data))) as png:
                    self.assertEqual(png.size, (400, 600))
                region = dict(image_id="scene", sha256=asset["sha256"], label="badge", points=[[30, 40], [60, 55]])
                args["regions"] = [region]
                result = (await client.call_tool("gsl_create", args)).structuredContent
                self.assertTrue(result["passed"], result)
                for concept in result["report"]["concepts"]:
                    if concept["passed"]:
                        self.assertEqual(concept["subjects"][0]["label"], "badge")
                Image.new("RGB", (600, 400), "orange").save(photo)
                stale = (await client.call_tool("gsl_create", args)).structuredContent
                self.assertFalse(stale["passed"])
                self.assertIn("stale", stale["diagnostics"][0]["message"])

    def test_creation_and_delivery(self):
        asyncio.run(self.workflow())

    async def workflow(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from gsl.creation_server import make_creation_server

        with TemporaryDirectory() as folder:
            design = Path(folder)/"invite.gsldesign"
            design.write_text('@design "Opening" { size:120mm 180mm; headline: title "OPEN"; action: fee "Free"; }')
            out = Path(folder)/"result"
            style = Path(folder)/"local.gslstyle"
            style.write_text('@style {prefer: portrait feature;}')
            tools = await make_creation_server(design).list_tools()
            self.assertNotIn("gsl_deliver", [t.name for t in tools])
            params = StdioServerParameters(command=sys.executable, args=[
                "-m", "gsl.mcp_server", str(design), "--create", "--out", str(out), "--style", str(style)])
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                info = (await client.call_tool("gsl_design")).structuredContent
                self.assertTrue(info["delivery_enabled"])
                self.assertEqual(info["style"], style.read_text())
                stale = await client.call_tool("gsl_create", {"expected_revision": "old"})
                self.assertTrue(stale.isError)
                result = await client.call_tool("gsl_create", {"expected_revision": info["revision"]})
                self.assertFalse(result.isError, str(result)[:300])
                report = result.structuredContent
                self.assertTrue(report["passed"], report)
                self.assertFalse(out.exists())
                args = {"expected_package": report["package"]}
                self.assertTrue((await client.call_tool("gsl_preview", dict(args, proof_id="../invite.gsldesign"))).isError)
                selected = next(p for p in report["proofs"] if p["name"] == report["report"]["selected"])
                proof = dict(args, proof_id=selected["proof_id"])
                png = base64.b64decode((await client.call_tool("gsl_preview", proof)).content[0].data)
                source = (await client.call_tool("gsl_source", proof)).structuredContent["source"]
                self.assertIn("OPEN", source)
                saved = (await client.call_tool("gsl_style", proof)).structuredContent["style"]
                self.assertIn("prefer: portrait feature;", saved)
                self.assertNotIn("OPEN", saved)
                style.write_text('@style {prefer: split;}')
                self.assertTrue((await client.call_tool("gsl_style", proof)).isError)
                self.assertTrue((await client.call_tool("gsl_deliver", args)).isError)
                style.write_text(info["style"])
                staged = next(Path(folder).glob("*/" + report["package"] + "/design.pdf"))
                original = staged.read_bytes()
                staged.write_bytes(b"changed")
                self.assertTrue((await client.call_tool("gsl_style", proof)).isError)
                self.assertTrue((await client.call_tool("gsl_deliver", args)).isError)
                self.assertFalse(out.exists())
                staged.write_bytes(original)
                design.write_text(info["source"]+" ")
                self.assertTrue((await client.call_tool("gsl_deliver", args)).isError)
                design.write_text(info["source"])
                self.assertTrue((await client.call_tool("gsl_deliver", args)).structuredContent["delivered"])
                self.assertEqual(source, (out/"design.gsl").read_text())
                self.assertEqual(png, (out/selected["name"]/"page-0001.png").read_bytes())
                self.assertTrue((await client.call_tool("gsl_deliver", args)).isError)
