import asyncio
import base64
import importlib.util
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra")
class CreationServerTests(unittest.TestCase):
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
            tools = await make_creation_server(design).list_tools()
            self.assertNotIn("gsl_deliver", [t.name for t in tools])
            params = StdioServerParameters(command=sys.executable, args=[
                "-m", "gsl.mcp_server", str(design), "--create", "--out", str(out)])
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                info = (await client.call_tool("gsl_design")).structuredContent
                self.assertTrue(info["delivery_enabled"])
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
                staged = next(Path(folder).glob("*/" + report["package"] + "/design.pdf"))
                original = staged.read_bytes()
                staged.write_bytes(b"changed")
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
