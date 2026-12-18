"""通过真实 stdio 客户端检查只读接口和热刷新，需安装可选的 mcp 包。"""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

try:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from mcp.server.mcpserver import MCPServer
except ImportError:
    MCPServer=None

SCRIPTS=Path(__file__).resolve().parents[1]/'scripts'


@unittest.skipUnless(MCPServer,'requires mcp 2.x')
class MCPTest(unittest.TestCase):
    def test_stdio(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            src=root/'src'
            src.mkdir()
            folder=root/'map'
            first=src/'main.py'
            first.write_text('def greeting(): return 10\ndef test_message(): greeting()\n',encoding='utf8')
            def refresh():
                subprocess.run([sys.executable,'-I','-B',str(SCRIPTS/'atlas.py'),'scan',
                                str(src),'--out',str(folder)],check=True,capture_output=True)
            refresh()

            async def check():
                p=StdioServerParameters(command=sys.executable,args=['-I','-B','-X','utf8',
                    str(SCRIPTS/'mcp_server.py'),'--out',str(folder)])
                async with stdio_client(p) as streams:
                    async with ClientSession(*streams) as client:
                        await client.initialize()
                        tools=(await client.list_tools()).tools
                        self.assertEqual(len(tools),10)
                        self.assertTrue(all(t.annotations.read_only_hint for t in tools))
                        async def ask(keyword):
                            result=await client.call_tool('atlas_search',{'query':keyword})
                            self.assertFalse(result.is_error)
                            return json.loads(result.content[0].text)['total']
                        self.assertGreater(await ask('greeting'),0)
                        first.write_text('def replacement(): return 9\n',encoding='utf8')
                        refresh()
                        self.assertEqual(await ask('greeting'),0)
                        self.assertEqual(await ask('replacement'),1)
                        bad=await client.call_tool('atlas_search',{'query':'x','limit':200})
                        self.assertTrue(bad.is_error)
            asyncio.run(asyncio.wait_for(check(),timeout=25))


if __name__=='__main__':
    unittest.main(verbosity=2)
