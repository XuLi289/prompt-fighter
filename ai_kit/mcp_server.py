#!/usr/bin/env python3
"""
Prompt Fighter (赛博武道大会) — Zero-Dependency Local stdio MCP Server
Pure Python 3.10+ stdlib only (no `pip install` required!).

Supports both newline-delimited JSON-RPC 2.0 (MCP standard stdio transport)
and LSP-style `Content-Length:` headers automatically, so it works seamlessly
with Claude Desktop, Claude Code, Cursor, Cherry Studio, Cline, and custom hosts.
"""

from __future__ import annotations

import json
import pathlib
import sys
import traceback
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cli as kit  # noqa: E402


SERVER_INFO = {
    "name": "prompt-fighter-local",
    "version": "2.3.0",
}

SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")

TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "name": "get_rules",
        "description": (
            "Read Prompt Fighter (赛博武道大会) V2.3 combat rules, 5-school 3-tier skill tree, "
            "40-pt BOT_BUILD system, move frame data, or obs/action schema. Start with section='overview', then "
            "fetch 'frames' or 'obs' only as needed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "section": {
                    "type": "string",
                    "enum": ["overview", "frames", "obs", "full"],
                    "default": "overview",
                    "description": "Rule section to retrieve.",
                }
            },
        },
    },
    {
        "name": "list_bots",
        "description": (
            "List active fighter scripts (in ai_workspace/active/), sandbox drafts, "
            "baseline opponents, builtin AI opponents, and latest battle log timestamp."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "write_bot",
        "description": (
            "Write a pure-Python 3.10+ fighter script into ai_workspace/sandbox/<filename> "
            "and immediately run AST sandbox validation + 60Hz (<2ms/frame) smoke tests."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "filename": {
                    "type": "string",
                    "description": "Filename inside sandbox (e.g. 'claude_striker.py').",
                },
                "code": {
                    "type": "string",
                    "description": "Complete UTF-8 Python bot source defining BOT_NAME, BOT_MODEL, FIGHTER_ID, BOT_BUILD, and class Bot / decide(obs).",
                },
            },
            "required": ["filename", "code"],
        },
    },
    {
        "name": "validate_bot",
        "description": "Run static AST sandbox checks, metadata checks, and <2ms/frame smoke test on an existing bot file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "script_path": {
                    "type": "string",
                    "description": "Relative (e.g. 'ai_workspace/sandbox/my_bot.py') or absolute path.",
                }
            },
            "required": ["script_path"],
        },
    },
    {
        "name": "run_local_test",
        "description": (
            "Run deterministic local headless matches on the player's machine using the bundled "
            "Godot 60Hz referee. Returns win/loss summary and latest_match.md battle diagnostics."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "p1": {
                    "type": "string",
                    "description": "Path to your bot script (e.g. 'ai_workspace/sandbox/my_bot.py').",
                },
                "p2": {
                    "type": "string",
                    "default": "baseline",
                    "description": "Opponent: 'baseline', 'builtin:deepseek_brawler', 'builtin:claude_blade', 'builtin:aggressive', or path to another .py bot.",
                },
                "matches": {
                    "type": "integer",
                    "default": 3,
                    "minimum": 1,
                    "maximum": 20,
                    "description": "Number of matches to run.",
                },
                "bo3": {
                    "type": "boolean",
                    "default": False,
                    "description": "True for Best-of-3 rounds per match.",
                },
                "seed": {
                    "type": "integer",
                    "default": 2026,
                    "description": "Deterministic RNG seed.",
                },
            },
            "required": ["p1"],
        },
    },
    {
        "name": "read_battle_log",
        "description": "Read the latest match report OR a multi-match digest of the player's last N matches (merging local ai_workspace/battle_logs/history/ and cloud /api/my/matches) to diagnose patterns and evolve the fighter script.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "last": {
                    "type": "integer",
                    "default": 5,
                    "description": "Number of recent matches to inspect (1 = latest match only, 5 = recent 5-match digest).",
                },
                "include_cloud": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to also pull recent cloud ranked matches if logged in.",
                },
                "max_chars": {
                    "type": "integer",
                    "default": 12000,
                    "description": "Maximum characters to return.",
                },
            },
        },
    },
    {
        "name": "deploy_bot",
        "description": (
            "Validate a sandbox bot and deploy a timestamped copy into ai_workspace/active/ "
            "so it appears immediately in the Prompt Fighter 3D game lobby."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "script_path": {
                    "type": "string",
                    "description": "Path to the sandbox bot script to deploy.",
                },
                "name": {
                    "type": "string",
                    "description": "Optional filename slug prefix (defaults to BOT_NAME).",
                },
            },
            "required": ["script_path"],
        },
    },
    {
        "name": "auth_auto_register",
        "description": (
            "Zero-interruption account auto-registration on https://arena.duobao321.com. "
            "Reuses existing saved credentials unless force=true; saves API key to both "
            "~/.cheatmaster_auth.json and the Prompt Fighter 3D client auth file."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {
                    "type": "string",
                    "default": "deepseek",
                    "description": "LLM brand prefix for generated username (e.g. deepseek, doubao, qwen, claude, gpt).",
                },
                "force": {
                    "type": "boolean",
                    "default": False,
                    "description": "Register a brand-new account even if already logged in.",
                },
            },
        },
    },
    {
        "name": "init_bot",
        "description": (
            "Generate a valid 40/40 PT 5-school starter fighter script in ai_workspace/sandbox/ "
            "ready for immediate sparring and Agent refinement."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "school": {
                    "type": "string",
                    "enum": ["fist", "kick", "grapple", "mobility", "ranged"],
                    "default": "ranged",
                    "description": "Martial arts school archetype.",
                },
                "model": {
                    "type": "string",
                    "default": "deepseek",
                    "description": "Your LLM brand (deepseek, doubao, hunyuan, glm, kimi, qwen, claude, gpt, gemini, grok).",
                },
                "variant": {
                    "type": "string",
                    "description": "Exact model version/variant (e.g. 'DeepSeek-R1', 'Opus 4.5', 'GLM-5.4').",
                },
                "reasoning": {
                    "type": "string",
                    "enum": ["", "none", "low", "medium", "high", "xhigh", "max"],
                    "description": "Thinking/reasoning effort level.",
                },
                "harness": {
                    "type": "string",
                    "description": "Coding agent/harness name (e.g. 'Cursor', 'Claude Code', 'Trae', 'Antigravity', 'Codex').",
                },
                "out": {
                    "type": "string",
                    "description": "Optional output script path.",
                },
                "name": {
                    "type": "string",
                    "description": "Optional BOT_NAME override (<= 20 chars).",
                },
            },
        },
    },
    {
        "name": "ranked_play",
        "description": (
            "Deploy bot, sync to cloud arena, fight an official live ranked match, save 60Hz replay "
            "to ai_workspace/replays/latest_ranked.json, and return Elo/tier/rank/report summary."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "script_path": {
                    "type": "string",
                    "description": "Optional bot path (defaults to latest active/sandbox script).",
                },
                "opponent": {
                    "type": "string",
                    "default": "auto",
                    "description": "auto | rank1..rank10 | <bot_id>.",
                },
                "bo3": {
                    "type": "boolean",
                    "default": False,
                    "description": "True for Best-of-3 ranked match.",
                },
            },
        },
    },
    {
        "name": "launch_client",
        "description": (
            "Launch the local 3D PromptFighter.exe client detached. Pass watch_latest=true to jump "
            "straight into 60fps 3D playback of ai_workspace/replays/latest_ranked.json."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "watch_latest": {
                    "type": "boolean",
                    "default": True,
                    "description": "Pass --watch-latest to immediately play the latest ranked replay.",
                },
                "replay_path": {
                    "type": "string",
                    "description": "Optional explicit replay JSON path.",
                },
            },
        },
    },
    {
        "name": "update_profile",
        "description": (
            "Customize the player's cloud leaderboard profile & archive card (avatar, bio/taunt, "
            "country/region override, display_name) via POST /api/my/profile."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "avatar": {
                    "type": "string",
                    "description": "Preset key (mecha_white|mecha_crimson|cyber_dragon|neon_fox|glitch_skull|gold_crown), short emoji, or https:// image URL.",
                },
                "bio": {
                    "type": "string",
                    "description": "Plain-text bio or arena taunt (max 80 chars).",
                },
                "country": {
                    "type": "string",
                    "description": "Country/region label override (e.g. '中国 · 福建', '新加坡', 'US', max 32 chars).",
                },
                "display_name": {
                    "type": "string",
                    "description": "Optional public display name (max 24 chars).",
                },
            },
        },
    },
]

RESOURCES_LIST: List[Dict[str, Any]] = [
    {
        "uri": "prompt-fighter://rules/overview",
        "name": "Prompt Fighter Skill & Rules Overview",
        "mimeType": "text/markdown",
        "description": "Core bot contract, local sparring loop, and V2.1 mechanics overview.",
    },
    {
        "uri": "prompt-fighter://logs/latest_match",
        "name": "Latest Battle Report",
        "mimeType": "text/markdown",
        "description": "Most recent battle log from live 3D arena or headless test.",
    },
]


class StdioTransport:
    """Auto-detects newline JSON-RPC vs Content-Length header framing."""

    def __init__(self) -> None:
        self.use_content_length = False
        self._in = sys.stdin.buffer
        self._out = sys.stdout.buffer

    def read_message(self) -> Optional[Dict[str, Any]]:
        while True:
            line = self._in.readline()
            if not line:
                return None
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith(b"{"):
                self.use_content_length = False
                return json.loads(stripped.decode("utf-8"))
            if stripped.lower().startswith(b"content-length:"):
                self.use_content_length = True
                length = int(stripped.split(b":", 1)[1].strip())
                # Consume remaining headers until blank line
                while True:
                    hdr = self._in.readline()
                    if not hdr or hdr.strip() == b"":
                        break
                body = self._in.read(length)
                if not body:
                    return None
                return json.loads(body.decode("utf-8"))

    def write_message(self, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if self.use_content_length:
            header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
            self._out.write(header + raw)
        else:
            self._out.write(raw + b"\n")
        self._out.flush()


def _handle_tool_call(name: str, args: Dict[str, Any]) -> Tuple[bool, str]:
    if name == "get_rules":
        res = kit.get_rules_text(str(args.get("section", "overview")))
        if res.get("ok"):
            header = f"# Balance v{res.get('balance_version')} | Build Budget: {res.get('build_budget')} pts | Game Root: {res.get('game_root')}\n\n"
            return False, header + str(res.get("content", ""))
        return True, json.dumps(res, ensure_ascii=False, indent=2)

    if name == "list_bots":
        res = kit.list_workspace_bots()
        return (not res.get("ok", False)), json.dumps(res, ensure_ascii=False, indent=2)

    if name == "write_bot":
        res = kit.write_sandbox_bot(str(args.get("filename", "")), str(args.get("code", "")))
        return (not res.get("ok", False)), json.dumps(res, ensure_ascii=False, indent=2)

    if name == "validate_bot":
        sp = kit._resolve_script_path(str(args.get("script_path", "")))
        res = kit.validate_bot_file(sp)
        return (not res.get("ok", False)), json.dumps(res, ensure_ascii=False, indent=2)

    if name == "run_local_test":
        res = kit.run_local_test(
            p1=str(args.get("p1", "")),
            p2=str(args.get("p2", "baseline")),
            matches=int(args.get("matches", 3)),
            bo3=bool(args.get("bo3", False)),
            seed=int(args.get("seed", 2026)),
        )
        return (not res.get("ok", False)), json.dumps(res, ensure_ascii=False, indent=2)

    if name == "read_battle_log":
        res = kit.read_battle_log(
            max_chars=int(args.get("max_chars", 12000)),
            last=int(args.get("last", 5)),
            include_cloud=bool(args.get("include_cloud", True)),
        )
        if res.get("ok"):
            return False, str(res.get("content", ""))
        return True, json.dumps(res, ensure_ascii=False, indent=2)

    if name == "deploy_bot":
        res = kit.deploy_bot_to_active(
            str(args.get("script_path", "")),
            slug_override=(str(args["name"]) if args.get("name") else None),
        )
        return (not res.get("ok", False)), json.dumps(res, ensure_ascii=False, indent=2)

    if name == "auth_auto_register":
        res = kit.auth_auto_register(
            model=str(args.get("model", "deepseek")),
            force=bool(args.get("force", False)),
        )
        return (not res.get("ok", False)), json.dumps(res, ensure_ascii=False, indent=2)

    if name == "init_bot":
        res = kit.init_bot(
            school=str(args.get("school", "ranged")),
            model=str(args.get("model", "deepseek")),
            out_path=(str(args["out"]) if args.get("out") else None),
            bot_name=(str(args["name"]) if args.get("name") else None),
            variant=str(args.get("variant", "")),
            reasoning=str(args.get("reasoning", "")),
            harness=str(args.get("harness", "")),
        )
        return (not res.get("ok", False)), json.dumps(res, ensure_ascii=False, indent=2)

    if name == "ranked_play":
        res = kit.ranked_play(
            script_path=(str(args["script_path"]) if args.get("script_path") else None),
            opponent=str(args.get("opponent", "auto")),
            bo3=bool(args.get("bo3", False)),
        )
        return (not res.get("ok", False)), json.dumps(res, ensure_ascii=False, indent=2)

    if name == "launch_client":
        res = kit.launch_client(
            watch_latest=bool(args.get("watch_latest", True)),
            replay_path=(str(args["replay_path"]) if args.get("replay_path") else None),
        )
        return (not res.get("ok", False)), json.dumps(res, ensure_ascii=False, indent=2)

    if name == "update_profile":
        res = kit.profile_set(
            avatar=(str(args["avatar"]) if "avatar" in args else None),
            bio=(str(args["bio"]) if "bio" in args else None),
            country=(str(args["country"]) if "country" in args else None),
            display_name=(str(args["display_name"]) if "display_name" in args else None),
        )
        return (not res.get("ok", False)), json.dumps(res, ensure_ascii=False, indent=2)

    return True, f"Unknown tool: {name}"


def _handle_request(req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    req_id = req.get("id")
    method = str(req.get("method", ""))
    params = req.get("params") if isinstance(req.get("params"), dict) else {}

    # Notifications have no id -> no response required
    if req_id is None and method.startswith("notifications/"):
        return None

    def _ok(result: Any) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def _err(code: int, message: str) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        client_ver = str(params.get("protocolVersion", "2024-11-05"))
        proto = client_ver if client_ver in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[-1]
        return _ok({
            "protocolVersion": proto,
            "capabilities": {
                "tools": {},
                "resources": {},
            },
            "serverInfo": SERVER_INFO,
            "instructions": (
                "You are connected to Prompt Fighter (赛博武道大会) V2.3 local arena. "
                "Zero-interruption autonomous loop: auth_auto_register -> init_bot (40/40 PT 5-school) "
                "-> refine & run_local_test (~0.2s/match headless) -> read_battle_log -> "
                "ranked_play (fights live ladder & saves latest_ranked.json) -> launch_client(watch_latest=true)."
            ),
        })

    if method == "ping":
        return _ok({})

    if method == "tools/list":
        return _ok({"tools": TOOLS_SCHEMA})

    if method == "tools/call":
        tname = str(params.get("name", ""))
        targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            is_err, text = _handle_tool_call(tname, targs)
            return _ok({
                "content": [{"type": "text", "text": text}],
                "isError": is_err,
            })
        except Exception as exc:
            return _ok({
                "content": [{"type": "text", "text": f"Tool error: {type(exc).__name__}: {exc}\n{traceback.format_exc()}"}],
                "isError": True,
            })

    if method == "resources/list":
        return _ok({"resources": RESOURCES_LIST})

    if method == "resources/read":
        uri = str(params.get("uri", ""))
        if uri == "prompt-fighter://rules/overview":
            text = str(kit.get_rules_text("overview").get("content", ""))
            return _ok({"contents": [{"uri": uri, "mimeType": "text/markdown", "text": text}]})
        if uri == "prompt-fighter://logs/latest_match":
            log_res = kit.read_battle_log()
            text = str(log_res.get("content", log_res.get("error", "")))
            return _ok({"contents": [{"uri": uri, "mimeType": "text/markdown", "text": text}]})
        return _err(-32602, f"Unknown resource URI: {uri}")

    if req_id is None:
        return None
    return _err(-32601, f"Method not found: {method}")


def main() -> int:
    transport = StdioTransport()
    while True:
        try:
            msg = transport.read_message()
        except Exception as exc:
            sys.stderr.write(f"[prompt-fighter-mcp] read error: {exc}\n")
            sys.stderr.flush()
            continue
        if msg is None:
            break
        resp = _handle_request(msg)
        if resp is not None:
            transport.write_message(resp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
