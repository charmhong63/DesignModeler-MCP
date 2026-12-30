"""Create machine-local stdio configurations, leaving existing Codex settings intact."""

import json
import sys
from pathlib import Path

from dm_mcp.jobs import ROOT, workbench


def main():
    exe = workbench()
    if not exe:
        sys.exit("Workbench not found. Set DM_MCP_RUNWB2 to the absolute path of RunWB2.exe and retry.")
    command = str(Path(sys.executable).absolute())
    args = ["-X", "utf8", str(ROOT / "server.py")]
    env = {"DM_MCP_RUNWB2": str(exe)}
    version = exe.parents[3].name
    if version.startswith("v") and version[1:].isdigit():
        env["AWP_ROOT" + version[1:]] = str(exe.parents[3])
    directory = ROOT / "client-config"
    directory.mkdir(exist_ok=True)
    stdio = {"command": command, "args": args, "env": env}
    (directory / "mcp.json").write_text(
        json.dumps({"mcpServers": {"designmodeler": stdio}}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    toml = (
        "[mcp_servers.designmodeler]\n"
        f"command = {json.dumps(command, ensure_ascii=False)}\n"
        f"args = {json.dumps(args, ensure_ascii=False)}\n"
        "startup_timeout_sec = 30\n"
        "tool_timeout_sec = 90\n\n"
        "[mcp_servers.designmodeler.env]\n"
    ) + "".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in env.items())
    (directory / "codex.toml").write_text(toml, encoding="utf-8")
    project = ROOT / ".codex" / "config.toml"
    if not project.exists():
        project.parent.mkdir(exist_ok=True)
        project.write_text(toml, encoding="utf-8")
    elif project.read_text(encoding="utf-8-sig") != toml:
        print(f"Existing project settings preserved. Merge {directory / 'codex.toml'} into {project} if needed.")
    print(f"Client configurations written to {directory}")


if __name__ == "__main__":
    main()
