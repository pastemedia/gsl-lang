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
                self.assertEqual(plan["requests"][0]["source_pixels"], [400, 600])
                overlay = plan["requests"][0]["targets"][-1]
                self.assertEqual(overlay["estimated_ppi"], 128)
                self.assertAlmostEqual(overlay["cropped_percent"], 33.33)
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
            self.assertNotIn("gsl_generate_image", [t.name for t in tools])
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

    def test_generated_original_review(self):
        asyncio.run(self.generated_workflow())

    async def generated_workflow(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        with TemporaryDirectory() as folder:
            root = Path(folder)
            design = root/"lake.gsldesign"
            design.write_text('''@design "Show" {size: 300px 300px; hero: photo "lake.png";
                image-prompt: photo "A misty lake"; headline: title "LAKE";}''')
            program = root/"provider"
            program.write_text('''#!/usr/bin/env python3
import json, sys
from pathlib import Path
r = json.load(sys.stdin)
assert "path" not in r
calls = Path(__file__).with_name("calls")
assert r["prompt"].startswith("A misty lake")
assert ("Leave the left third clear" in r["prompt"]) == calls.exists()
with calls.open("a") as f:
    f.write("x")
sys.stdout.buffer.write(calls.with_name(str(calls.stat().st_size)+".png").read_bytes())
''')
            program.chmod(0o700)
            for index, color in enumerate(("navy", "black"), 1):
                Image.new("RGB", (600, 600), color).save(root/f"{index}.png")
            params = StdioServerParameters(command=sys.executable, args=[
                "-m", "gsl.mcp_server", str(design), "--create", "--out", str(root/"out"),
                "--image-provider", str(program)])
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                info = (await client.call_tool("gsl_design")).structuredContent
                self.assertTrue(info["generation_enabled"])
                args = {"expected_revision": info["revision"]}
                self.assertFalse((await client.call_tool("gsl_create", args)).structuredContent["passed"])
                generate = "gsl_generate_image"
                for name in ("title", "lake.png", "../photo"):
                    self.assertTrue((await client.call_tool(generate, dict(args, image_id=name))).isError)
                self.assertFalse((root/"calls").exists())
                first = (await client.call_tool(generate, dict(args, image_id="photo"))).structuredContent
                self.assertNotEqual(first["revision"], info["revision"])
                self.assertTrue((await client.call_tool("gsl_create", args)).isError)
                args["expected_revision"] = first["revision"]
                request = dict(args, image_id="photo")
                self.assertEqual((await client.call_tool(generate, request)).structuredContent, first)
                self.assertTrue((await client.call_tool(generate, dict(request, replace_sha256="bad"))).isError)
                self.assertEqual((root/"calls").read_text(), "x")
                initial = (await client.call_tool("gsl_create", args)).structuredContent
                self.assertTrue(initial["passed"], initial)
                request["replace_sha256"] = first["sha256"]
                self.assertTrue((await client.call_tool(generate, dict(request, framing="arbitrary text"))).isError)
                request["framing"] = "space-left"
                second = (await client.call_tool(generate, request)).structuredContent
                self.assertNotEqual(second["sha256"], first["sha256"])
                self.assertTrue((await client.call_tool("gsl_deliver", {"expected_package": initial["package"]})).isError)
                args["expected_revision"] = second["revision"]
                plan = (await client.call_tool("gsl_image_plan", args)).structuredContent
                self.assertTrue(plan["ready"])
                self.assertEqual(plan["requests"][0]["status"], "staged")
                self.assertEqual(plan["requests"][0]["source_pixels"], [600, 600])
                self.assertTrue(all(t["resolution_ok"] for t in plan["requests"][0]["targets"]))
                self.assertEqual(plan["requests"][0]["framing"], "space-left")
                self.assertEqual(plan["requests"][0]["previous_sha256"], first["sha256"])
                restore = dict(args, image_id="photo", previous_sha256="stale")
                self.assertTrue((await client.call_tool("gsl_restore_image", restore)).isError)
                restore["previous_sha256"] = first["sha256"]
                self.assertEqual((await client.call_tool("gsl_restore_image", restore)).structuredContent, first)
                self.assertTrue((await client.call_tool("gsl_deliver", {"expected_package": initial["package"]})).isError)
                restore.update(expected_revision=first["revision"], previous_sha256=second["sha256"])
                self.assertEqual((await client.call_tool("gsl_restore_image", restore)).structuredContent, second)
                result = await client.call_tool("gsl_asset", dict(args, image_id="photo"))
                asset = json.loads(result.content[0].text)
                self.assertEqual(asset["sha256"], second["sha256"])
                args["regions"] = [dict(image_id="photo", sha256=asset["sha256"], label="lake",
                                        points=[[30, 40], [60, 55]])]
                for _ in range(2):
                    proof = (await client.call_tool("gsl_create", args)).structuredContent
                    self.assertTrue(proof["passed"], proof)
                    self.assertEqual(proof["report"]["assets"]["lake.png"]["sha256"], second["sha256"])
                self.assertEqual((root/"calls").read_text(), "xx")
                self.assertFalse((root/"lake.png").exists())
                delivered = await client.call_tool("gsl_deliver", {"expected_package": proof["package"]})
                self.assertTrue(delivered.structuredContent["delivered"])
                self.assertEqual((root/"out/lake.png").read_bytes(), (root/"2.png").read_bytes())
                (root/"lake.png").write_bytes((root/"1.png").read_bytes())
                self.assertTrue((await client.call_tool("gsl_asset", dict(expected_revision=second["revision"],
                                                                         image_id="photo"))).isError)
                local = (await client.call_tool("gsl_design")).structuredContent
                self.assertEqual(local["revision"], info["revision"])
                self.assertTrue((await client.call_tool(generate, dict(expected_revision=local["revision"],
                                                                       image_id="photo"))).isError)

    def test_generation_failure_and_input_changes(self):
        asyncio.run(self.generation_failures())

    async def generation_failures(self):
        from gsl.creation_server import make_creation_server
        from mcp.server.fastmcp.exceptions import ToolError

        with TemporaryDirectory() as folder:
            design = Path(folder)/"two.gsldesign"
            design.write_text('''@design "Two" {size:300px 300px;
                hero: first "first.png"; supporting: second "second.png";
                image-prompt: first "Lake"; image-prompt: second "Sky";}''')
            stream = BytesIO()
            Image.new("RGB", (300, 300), "navy").save(stream, "PNG")
            calls = []

            def provider(request):
                calls.append(request["image_id"])
                if len(calls) == 3:
                    return b"invalid"
                if len(calls) == 4:
                    design.write_text(design.read_text()+" ")
                return stream.getvalue()

            server = make_creation_server(design, image_provider=provider)

            async def call(name, **kwargs):
                return (await server.call_tool(name, kwargs))[-1]

            revision = (await call("gsl_design"))["revision"]
            first = await call("gsl_generate_image", expected_revision=revision, image_id="first")
            partial = await call("gsl_image_plan", expected_revision=first["revision"])
            self.assertFalse(partial["ready"])
            second = await call("gsl_generate_image", expected_revision=first["revision"], image_id="second")
            args = dict(expected_revision=second["revision"], image_id="first", replace_sha256=first["sha256"])
            with self.assertRaises(ToolError):
                await call("gsl_generate_image", **args)
            self.assertTrue((await call("gsl_image_plan", expected_revision=second["revision"]))["ready"])
            with self.assertRaises(ToolError):
                await call("gsl_generate_image", **args)
            current = (await call("gsl_design"))["revision"]
            self.assertNotEqual(current, second["revision"])
            plan = await call("gsl_image_plan", expected_revision=current)
            self.assertEqual([r["status"] for r in plan["requests"]], ["generate", "generate"])
            self.assertEqual(calls, ["first", "second", "first", "first"])
