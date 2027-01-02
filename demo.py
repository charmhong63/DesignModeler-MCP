"""Use the official MCP client to exercise the same stdio interface as an AI host."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run(args):
    env = {k: v for k, v in os.environ.items() if k.startswith(("DM_MCP_", "AWP_ROOT"))}
    params = StdioServerParameters(command=sys.executable, args=[str(Path(__file__).with_name("server.py"))], env=env)
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        print("Tools", [t.name for t in (await client.list_tools()).tools], flush=True)

        async def call(name, **kwargs):
            reply = await client.call_tool(name, kwargs)
            if reply.isError:
                raise RuntimeError(reply.content[0].text)
            return reply.structuredContent

        print(await call("dm_info"), flush=True)
        if args.live:
            editors = (await call("dm_live_sessions"))["sessions"]
            print(json.dumps(editors, indent=2, ensure_ascii=False))
            if args.pid or len(editors) == 1:
                state = await call("dm_live_attach", pid=args.pid or editors[0]["pid"])
                print(json.dumps(state, indent=2, ensure_ascii=False))
            elif not editors:
                print("No available DesignModeler window on the current desktop.")
            else:
                print("Choose one editor with --live --pid <pid>.")
            return
        if args.job:
            result = await call("dm_job", job_id=args.job)
        else:
            request = await call("dm_example", example=args.example)
            check = await call("dm_build", **request, dry_run=True)
            print("Validated features", check["feature_count"], flush=True)
            if args.dry_run:
                print(check["script"])
                return
            result = await call("dm_build", **request, wait_seconds=0)
        while result["status"] in ("starting", "running"):
            print(result, flush=True)
            result = await call("dm_job", job_id=result["job_id"], wait_seconds=10)
        print(json.dumps(result, indent=2, ensure_ascii=False), flush=True)
        if result["status"] != "completed":
            raise RuntimeError("The build or an export failed. See the above result.")
        if args.image:
            import base64
            response = await client.call_tool("dm_preview", {"job_id": result["job_id"], "view": args.image})
            if response.isError:
                raise RuntimeError(response.content[0].text)
            png = Path(result["directory"]) / f"{args.image}.png"
            png.write_bytes(base64.b64decode(response.content[0].data))
            print("Image", png)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--example", choices=["plate", "shaft", "bracket", "elbow", "loft", "cavity"], default="plate")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print JScript without launching Ansys")
    parser.add_argument("--job", help="Check an existing job instead of starting a new build")
    parser.add_argument("--live", action="store_true", help="List and inspect open editors without modifying geometry")
    parser.add_argument("--pid", type=int, help="Select the open DesignModeler process for --live")
    parser.add_argument("--image", choices=["iso", "top", "front", "right"], help="Save the dm_preview result")
    args = parser.parse_args()
    if args.live and (args.dry_run or args.job or args.image):
        parser.error("Use --live alone or with --pid")
    if args.pid is not None and (not args.live or args.pid <= 0):
        parser.error("Use a positive --pid with --live")
    asyncio.run(run(args))
