import asyncio
import base64
import importlib.util
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra")
class MCPTests(unittest.TestCase):
    def test_stdio_design_workflow(self):
        asyncio.run(self.workflow())

    async def workflow(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        root = Path(__file__).resolve().parents[1] / "examples" / "briefs"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "draft.gsl"
            good = (root / "invitation.gsl").read_text()
            draft = good.replace("94mm 14mm", "90mm 14mm")
            path.write_text(draft)
            params = StdioServerParameters(command=sys.executable, args=[
                "-m", "gsl.mcp_server", str(path), "--brief", str(root / "exhibition.gslbrief"),
                "--profile", str(root / "gallery.gslbrand")])
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tools = await client.list_tools()
                self.assertEqual({t.name for t in tools.tools},
                                 {"gsl_design", "gsl_review", "gsl_preview", "gsl_repair"})
                design = (await client.call_tool("gsl_design")).structuredContent
                self.assertEqual(design["source"], draft)
                self.assertIn("@brief", design["brief"])
                self.assertIn("@tokens", design["profile"])
                report = (await client.call_tool("gsl_review")).structuredContent
                self.assertFalse(report["passed"])
                self.assertEqual(report["revision"], design["revision"])
                args = {"expected_revision": report["revision"]}
                result = (await client.call_tool("gsl_repair", args)).structuredContent
                self.assertTrue(result["review"]["passed"])
                self.assertEqual(result["source"], good)
                images = []
                for repaired in (False, True):
                    preview = await client.call_tool("gsl_preview", dict(args, page=1, repaired=repaired))
                    self.assertFalse(preview.isError, str(preview)[:200])
                    images.append(base64.b64decode(preview.content[0].data))
                    self.assertTrue(images[-1].startswith(b"\x89PNG"))
                self.assertNotEqual(*images)
                self.assertTrue((await client.call_tool("gsl_preview", dict(args, page=0))).isError)
                self.assertEqual(path.read_text(), draft)
                self.assertEqual(list(path.parent.iterdir()), [path])
                path.write_text("broken")
                self.assertTrue((await client.call_tool("gsl_repair", args)).isError)
                self.assertTrue((await client.call_tool("gsl_preview", dict(args, page=1))).isError)
                failure = (await client.call_tool("gsl_review")).structuredContent
                self.assertFalse(failure["passed"])
                self.assertTrue(failure["diagnostics"])
