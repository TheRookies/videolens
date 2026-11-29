"""Regression tests for the stdio server itself (offline: no YouTube needed).

0.3.1 and earlier hung over real stdio on Windows because ffmpeg and native libraries shared the
MCP request pipe, and any slow tool froze the whole server. Calling functions directly never showed it.
"""
import asyncio
import sys
from datetime import timedelta

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from videolens import server as s

# A server with two extra tools: one starts a child process that reads stdin, one is slow.
_PROBE = """
import subprocess, sys, time
from videolens import server as s

@s.tool
def probe_child() -> str:
    child = [sys.executable, "-c", "import sys; print(len(sys.stdin.buffer.read()))"]
    return subprocess.run(child, capture_output=True, text=True, timeout=20).stdout.strip()

@s.tool
def probe_slow() -> str:
    time.sleep(4)
    return "slow done"

s.main()
"""


def test_children_cannot_touch_the_protocol_pipe_and_slow_tools_do_not_block():
    async def scenario():
        params = StdioServerParameters(command=sys.executable, args=["-c", _PROBE])
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as session:
                await session.initialize()
                limit = timedelta(seconds=30)
                # the child inherits stdin: it must see an empty null device, not wait on the MCP pipe
                child = await session.call_tool("probe_child", {}, read_timeout_seconds=limit)
                assert child.content[0].text == "0"
                slow = asyncio.create_task(session.call_tool("probe_slow", {}, read_timeout_seconds=limit))
                await asyncio.sleep(0.5)
                await asyncio.wait_for(session.list_tools(), timeout=2)  # answered while probe_slow runs
                assert not slow.done()
                assert (await slow).content[0].text == "slow done"
                doctor_tools = {t.name for t in (await session.list_tools()).tools}
                assert "doctor" in doctor_tools

    asyncio.run(asyncio.wait_for(scenario(), timeout=60))


def test_every_ffmpeg_command_disables_stdin():
    assert "-nostdin" in s._ffmpeg_base("")


def test_tool_returns_plain_function_for_direct_use():
    assert not asyncio.iscoroutinefunction(s.video_info)


def test_newest_first_puts_undated_results_last():
    entries = [{"id": "a", "upload_date": "20240101"}, {"id": "b"}, {"id": "c", "upload_date": "20261101"}]
    assert [e["id"] for e in s._newest_first(entries)] == ["c", "a", "b"]


def test_search_keeps_videos_only():
    assert s._is_video({"id": "x", "url": "https://www.youtube.com/watch?v=x"})
    assert s._is_video({"id": "x", "url": "https://www.youtube.com/shorts/x"})
    assert not s._is_video({"id": "PL1", "url": "https://www.youtube.com/playlist?list=PL1"})
    assert not s._is_video({"id": "UC1", "url": "https://www.youtube.com/channel/UC1"})
