"""One MCP stdio session against the engine server, as a user's local agent would open it, with every call recorded.

`session(...)` starts `python -m hicagent.mcp_server` as a subprocess in a caller directory (deliveries go to the
server's working directory) and yields an async `call(tool, **arguments)` that returns (reply, structured value).
The transcript (tool, arguments, seconds, error flag, reply text) is kept on the session object.
HICAGENT_E2E_PYTHONPATH is appended to the server's import path (a runner plugin supplied by the caller).
"""
import json
import os
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / 'assets'


def value_of(reply):
    """The structured value of a reply, else the JSON of its first text block, else None."""
    value = getattr(reply, 'structured_content', None) or getattr(reply, 'structuredContent', None)
    if value is not None:
        return value
    for block in reply.content:
        if getattr(block, 'type', None) == 'text':
            try:
                return json.loads(block.text)
            except ValueError:
                return None
    return None


def text_of(reply):
    return '\n'.join(block.text for block in reply.content if getattr(block, 'type', None) == 'text')


class Session:
    def __init__(self, client):
        self.client, self.transcript = client, []

    async def call(self, tool, **arguments):
        start = time.perf_counter()
        reply = await self.client.call_tool(tool, arguments)
        self.transcript.append(dict(tool=tool, arguments=arguments, seconds=round(time.perf_counter() - start, 3),
                                    is_error=bool(reply.is_error), text=text_of(reply)))
        return reply, value_of(reply)


@asynccontextmanager
async def session(workspace, registry, caller, env=None, dataset='toy'):
    """An initialized client session to a fresh server process for `workspace`; the process ends on exit."""
    caller = Path(caller)
    caller.mkdir(parents=True, exist_ok=True)
    environment = {**os.environ, 'MPLCONFIGDIR': os.environ.get('MPLCONFIGDIR') or str(caller / 'mpl'),
                   'HICAGENT_REGISTRY': str(registry), 'PYTHONPATH': os.pathsep.join(
                       [str(ROOT / 'src'), str(ROOT), *filter(None, [os.environ.get('HICAGENT_E2E_PYTHONPATH')])])}
    for key, value in (env or {}).items():
        if value is None:
            environment.pop(key, None)
        else:
            environment[key] = value
    server = StdioServerParameters(command=sys.executable, cwd=str(caller), env=environment, args=[
        '-m', 'hicagent.mcp_server', '--dataset', dataset, '--workspace', str(workspace),
        '--assets', str(ASSETS), '--registry', str(registry)])
    async with stdio_client(server) as streams:
        async with ClientSession(*streams) as client:
            await client.initialize()
            yield Session(client)
