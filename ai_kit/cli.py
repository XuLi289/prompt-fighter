#!/usr/bin/env python3
"""
Prompt Fighter (赛博武道大会) — Bundled Local AI Kit CLI
Zero third-party dependencies (Python 3.10+ stdlib only, UTF-8).

Designed to ship directly inside the game directory (`ai_kit/cli.py`) so any
AI Coding Agent (Claude Code, Cursor, Codex, Antigravity, OpenClaw, Trae) or
the game client itself can:
  - inspect rules / balance patch
  - validate bot scripts (AST + metadata + 60Hz <2ms smoke test)
  - run local headless sparring via `ai_workspace/runner/test_bot.py`
  - read latest battle logs (`latest_match.md` / `.json`)
  - deploy verified bots to `ai_workspace/active/<slug>_<YYYYMMDD_HHMM>.py`
  - install the bundled Agent Skill into detected local agent directories
  - generate ready-to-paste local MCP (`mcp_server.py`) JSON config
"""

from __future__ import annotations

import argparse
import ast
import datetime
import importlib.util
import json
import os
import pathlib
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple


GAME_ROOT = pathlib.Path(__file__).resolve().parents[1]
AI_KIT_DIR = GAME_ROOT / "ai_kit"
SKILL_SRC_DIR = AI_KIT_DIR / "skill" / "prompt-fighter"
MCP_SERVER_PATH = AI_KIT_DIR / "mcp_server.py"
WORKSPACE_DIR = GAME_ROOT / "ai_workspace"
SANDBOX_DIR = WORKSPACE_DIR / "sandbox"
ACTIVE_DIR = WORKSPACE_DIR / "active"
BASELINES_DIR = WORKSPACE_DIR / "baselines"
LOGS_DIR = WORKSPACE_DIR / "battle_logs"
REPLAYS_DIR = WORKSPACE_DIR / "replays"
TEST_BOT_PATH = WORKSPACE_DIR / "runner" / "test_bot.py"
README_PATH = GAME_ROOT / "README.md"
BALANCE_PATCH_PATH = GAME_ROOT / "data" / "balance_patch.json"
AUTH_FILE_PATH = pathlib.Path.home() / ".cheatmaster_auth.json"
DEFAULT_SERVER_URL = "https://arena.duobao321.com"
CLIENT_USER_AGENT = "PromptFighter-Client/2.3"
GODOT_APP_NAME = "赛博武道大会 Prompt Fighter"
VALID_SCHOOLS = ("fist", "kick", "grapple", "mobility", "ranged")

BRAND_DISPLAY_PREFIX: Dict[str, str] = {
    "deepseek": "DeepSeek",
    "doubao": "Doubao",
    "hunyuan": "Hunyuan",
    "glm": "GLM",
    "kimi": "Kimi",
    "qwen": "Qwen",
    "stepfun": "StepFun",
    "minimax": "MiniMax",
    "ernie": "ERNIE",
    "claude": "Claude",
    "gpt": "GPT",
    "openai": "GPT",
    "gemini": "Gemini",
    "grok": "Grok",
    "codex": "Codex",
    "cursor": "Cursor",
    "trae": "Trae",
    "antigravity": "AGY",
    "openclaw": "OpenClaw",
}

MAX_CODE_BYTES = 128 * 1024
ALLOWED_IMPORTS = frozenset({
    "__future__",
    "math",
    "random",
    "collections",
    "itertools",
    "functools",
    "bisect",
    "heapq",
    "typing",
    "dataclasses",
    "enum",
    "copy",
    "statistics",
    "json",
    "re",
})
BLOCKED_CALLS = frozenset({
    "open",
    "eval",
    "exec",
    "compile",
    "__import__",
    "input",
    "breakpoint",
    "exit",
    "quit",
})
VALID_FIGHTERS = ("blade_gunner", "blood_brawler")


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _find_python_exe() -> str:
    """Prefer bundled embeddable python/python.exe inside game root before system Python."""
    for cand in (
        GAME_ROOT / "python" / "python.exe",
        GAME_ROOT / "python" / "bin" / "python3",
        GAME_ROOT / "python" / "bin" / "python",
    ):
        if cand.is_file():
            return str(cand)
    return sys.executable or "python"


def _default_server_url(explicit: str = "") -> str:
    if explicit and explicit.strip():
        return explicit.strip().rstrip("/")
    env_srv = (os.environ.get("CHEATMASTER_SERVER") or "").strip()
    if env_srv:
        return env_srv.rstrip("/")
    auth = _load_saved_auth()
    saved = str(auth.get("server") or auth.get("server_url") or "").strip()
    if saved:
        return saved.rstrip("/")
    return DEFAULT_SERVER_URL


def _client_auth_path() -> Optional[pathlib.Path]:
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            return pathlib.Path(appdata) / "Godot" / "app_userdata" / GODOT_APP_NAME / "cloud_auth.json"
    elif sys.platform == "darwin":
        return pathlib.Path.home() / "Library" / "Application Support" / "Godot" / "app_userdata" / GODOT_APP_NAME / "cloud_auth.json"
    else:
        xdg = os.environ.get("XDG_DATA_HOME", "").strip()
        base = pathlib.Path(xdg) if xdg else (pathlib.Path.home() / ".local" / "share")
        return base / "godot" / "app_userdata" / GODOT_APP_NAME / "cloud_auth.json"
    return None


def _load_saved_auth() -> Dict[str, Any]:
    for cand in (AUTH_FILE_PATH, _client_auth_path()):
        if cand is not None and cand.is_file():
            try:
                data = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(data, dict) and str(data.get("api_key", "")).strip():
                    return data
            except Exception:
                pass
    return {}


def _save_auth_everywhere(
    server_url: str,
    username: str,
    api_key: str,
    user_id: int = 0,
    email: str = "",
) -> List[str]:
    srv = server_url.rstrip("/")
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    saved_paths: List[str] = []

    cli_payload = {
        "server": srv,
        "server_url": srv,
        "user_id": int(user_id or 0),
        "username": username,
        "email": email,
        "api_key": api_key,
        "saved_at": now_str,
    }
    AUTH_FILE_PATH.write_text(json.dumps(cli_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        if os.name != "nt":
            os.chmod(AUTH_FILE_PATH, 0o600)
    except Exception:
        pass
    saved_paths.append(str(AUTH_FILE_PATH))

    client_path = _client_auth_path()
    if client_path is not None:
        try:
            client_path.parent.mkdir(parents=True, exist_ok=True)
            client_payload = {
                "server": srv,
                "user_id": int(user_id or 0),
                "username": username,
                "email": email,
                "api_key": api_key,
                "guest_mode": False,
                "saved_at": now_str,
            }
            client_path.write_text(json.dumps(client_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            saved_paths.append(str(client_path))
        except Exception:
            pass
    return saved_paths


def _mask_key(key: str) -> str:
    if len(key) <= 14:
        return key
    return f"{key[:10]}...{key[-6:]}"


def _http_json(
    url: str,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    api_key: str = "",
    timeout: float = 30.0,
) -> Tuple[int, Dict[str, Any]]:
    headers = {
        "User-Agent": CLIENT_USER_AGENT,
        "Accept": "application/json",
    }
    if api_key:
        headers["X-API-Key"] = api_key
    data_bytes: Optional[bytes] = None
    if payload is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip() else {}
            return int(resp.status), (parsed if isinstance(parsed, dict) else {"raw": parsed})
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip() else {}
        except Exception:
            parsed = {"ok": False, "error": raw or f"HTTP {exc.code}"}
        if not isinstance(parsed, dict):
            parsed = {"ok": False, "error": str(parsed)}
        return int(exc.code), parsed
    except Exception as exc:
        return 0, {"ok": False, "error": f"Network error: {type(exc).__name__}: {exc}"}


def _compute_rank_tier(elo: float, global_rank: int = 999) -> Dict[str, str]:
    if global_rank == 1:
        return {"id": "agi_skynet", "cn": "AGI · 天网", "en": "AGI · Skynet", "icon": "👑"}
    e = float(elo)
    if e >= 2500.0 and global_rank <= 10:
        return {"id": "singularity", "cn": "终极奇点", "en": "Singularity", "icon": "🌌"}
    if e >= 2300.0:
        return {"id": "ascended", "cn": "机械飞升", "en": "Ascended", "icon": "⚡"}
    if e >= 2100.0:
        return {"id": "flagship", "cn": "满血旗舰", "en": "Flagship", "icon": "🔥"}
    if e >= 1900.0:
        return {"id": "zero_shot", "cn": "零样本秒杀", "en": "Zero-Shot", "icon": "💎"}
    if e >= 1700.0:
        return {"id": "deep_think", "cn": "深度思考", "en": "Deep Think", "icon": "🧠"}
    if e >= 1500.0:
        return {"id": "low_temp", "cn": "稳定输出", "en": "Low Temp", "icon": "❄"}
    if e >= 1300.0:
        return {"id": "context_lost", "cn": "忘了上下文", "en": "Context Lost", "icon": "📎"}
    return {"id": "hallucinating", "cn": "幻觉发作", "en": "Hallucinating", "icon": "🌀"}


def _safe_slug(raw: str, fallback: str = "ai_fighter") -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", (raw or "").strip()).strip("_").lower()
    if not s:
        s = fallback
    return s[:36]


def _resolve_script_path(path_str: str) -> pathlib.Path:
    p = pathlib.Path(path_str)
    if not p.is_absolute():
        cand = GAME_ROOT / p
        if cand.exists():
            return cand.resolve()
        cand_sb = SANDBOX_DIR / p
        if cand_sb.exists():
            return cand_sb.resolve()
        cand_ac = ACTIVE_DIR / p
        if cand_ac.exists():
            return cand_ac.resolve()
        return cand.resolve()
    return p.resolve()


def _make_smoke_obs(fighter_id: str) -> Dict[str, Any]:
    """Minimal realistic V2.1 obs dict for <2ms local smoke verification."""
    def _fighter(idx: int, fid: str, x: float, facing: int) -> Dict[str, Any]:
        return {
            "idx": idx,
            "id": fid,
            "x": x,
            "y": 700.0,
            "z": 0.0,
            "vx": 0.0,
            "vy": 0.0,
            "vz": 0.0,
            "facing": facing,
            "hp": 1050.0,
            "max_hp": 1050.0,
            "hp_ratio": 1.0,
            "rage": 20.0,
            "public_ults": {
                "overdrive": {"progress": 0, "target": 8, "ready": False, "active_timer": 0.0},
                "truck": {"progress": 0, "target": 6, "ready": False},
                "fleet": {"progress": 0, "target": 5, "ready": False},
            },
            "cheat_ready": [],
            "overdrive_timer": 0.0,
            "god_timer": 0.0,
            "shield_timer": 0.0,
            "cheat_qi": 0.0,
            "cheat_max_qi": 200.0,
            "cheat_stars": 0,
            "cheat_god_frames": 0,
            "cheat_cd": 0.0,
            "gravity_meter": 0.0,
            "gravity_broken": False,
            "guard_gauge": 100.0,
            "guard_max": 100.0,
            "guard_break_frames": 0,
            "passive_timer": 0.0,
            "negative_warning": False,
            "negative_penalty": False,
            "state": "IDLE",
            "state_frame": 12,
            "move_id": "",
            "move_frame": 0,
            "hitstun_frames": 0,
            "parry_stun_frames": 0,
            "knockdown_frames": 0,
            "invuln_frames": 0,
            "super_armor": False,
            "low_profile_z": 108.0,
            "guard_press_frames": 0,
            "parry_cooldown_frames": 0,
            "rebound_frames": 0,
            "rebound_cd": 0.0,
            "dash_cd": 0.0,
            "dash_frames": 0,
            "dash_kind": "",
            "is_crouching": False,
            "parry_riposte_window": 0,
            "recent_block_frames": 0,
            "throw_tech_window": 0,
            "evade_buff_timer": 0.0,
            "is_sprinting": False,
            "air_special_used": False,
            "air_hang_frames": 0,
            "air_invuln_frames": 0,
            "cooldowns": {"heavy": 0.0, "skill1": 0.0, "skill2": 0.0, "skill3": 0.0, "light_air": 0.0, "dash": 0.0},
            "skill2_chain_step": 0,
            "skill2_chain_window": 0,
            "combo_count": 0,
            "combo_damage": 0.0,
            "counter_buff_timer": 0.0,
            "overclock_ratio": 0.0,
            "sponsor_buff": {"kind": "", "faction": "", "time_left": 0.0, "dmg_mult": 1.0, "spd_mult": 1.0, "cd_mult": 1.0, "slow_timer": 0.0},
            "build": {"unified_chassis": True, "skills": {}, "traits": [], "stats": {}, "moves": {}, "morphs": {}, "points_spent": 0, "budget": 36},
            "stats": {},
        }

    return {
        "frame": 60,
        "time_left": 89.0,
        "round_num": 1,
        "bo3": False,
        "rounds_won": [0, 0],
        "round_over": False,
        "match_over": False,
        "match_winner": -1,
        "hitstop_frames": 0,
        "cutin_frames": 0,
        "llm_avatar_enabled": False,
        "cheat_max_qi": 200.0,
        "arena": {
            "stage_id": "orbital_dojo_3d",
            "p1_faction": "claude",
            "p2_faction": "deepseek",
            "min_x": 72.0,
            "max_x": 1528.0,
            "min_y": 548.0,
            "max_y": 852.0,
            "effective_min_x": 72.0,
            "effective_max_x": 1528.0,
            "overtime_active": False,
            "gravity": 1950.0,
            "covers": [],
            "beacons": [],
            "drops": [],
            "sponsor_hazards": [],
        },
        "self": _fighter(0, fighter_id, 620.0, 1),
        "opponent": _fighter(1, "blood_brawler", 960.0, -1),
        "projectiles": [],
        "hazards": [],
    }


def _estimate_build_points(build: Any) -> Tuple[int, List[str]]:
    if not isinstance(build, dict) or not build:
        return 0, []
    warnings: List[str] = []
    pts = 0
    skill_levels = build.get("skill_levels", {})
    if isinstance(skill_levels, dict):
        for sk, lv in skill_levels.items():
            try:
                ilv = int(lv)
                if ilv < 1 or ilv > 3:
                    warnings.append(f"skill_levels.{sk}={ilv} outside 1..3")
                ilv_c = max(1, min(3, ilv))
                if ilv_c == 2:
                    pts += 2
                elif ilv_c == 3:
                    pts += 5
            except (TypeError, ValueError):
                warnings.append(f"skill_levels.{sk} is not an integer")
    traits = build.get("traits", [])
    if isinstance(traits, list):
        if len(traits) > 2:
            warnings.append(f"traits count {len(traits)} exceeds max 2 (engine will truncate)")
        pts += min(len(traits), 2) * 3
    morphs = build.get("morphs", {})
    if isinstance(morphs, dict):
        pts += len([v for v in morphs.values() if v]) * 2
    stats = build.get("stats", {})
    if isinstance(stats, dict):
        for k, v in stats.items():
            try:
                iv = int(v)
                if iv < 0 or iv > 6:
                    warnings.append(f"stats.{k}={iv} outside 0..6")
                pts += max(0, min(6, iv))
            except (TypeError, ValueError):
                warnings.append(f"stats.{k} is not an integer")
    moves = build.get("moves", {})
    if isinstance(moves, dict):
        for mv, dims in moves.items():
            if isinstance(dims, dict):
                for dk, dv in dims.items():
                    try:
                        iv = int(dv)
                        if iv < 0 or iv > 3:
                            warnings.append(f"moves.{mv}.{dk}={iv} outside 0..3")
                        pts += max(0, min(3, iv))
                    except (TypeError, ValueError):
                        warnings.append(f"moves.{mv}.{dk} is not an integer")
    if pts > 40:
        warnings.append(f"BOT_BUILD spends ~{pts} pts (> 40 budget; engine will auto-trim)")
    return pts, warnings


def validate_bot_file(script_path: pathlib.Path, smoke_ticks: int = 12) -> Dict[str, Any]:
    """Static AST check + metadata extraction + <2ms runtime smoke test."""
    res: Dict[str, Any] = {
        "ok": False,
        "path": str(script_path),
        "errors": [],
        "warnings": [],
        "meta": {},
        "smoke": {},
    }
    if not script_path.is_file():
        res["errors"].append(f"File not found: {script_path}")
        return res

    raw_bytes = script_path.read_bytes()
    if len(raw_bytes) == 0:
        res["errors"].append("Script file is empty.")
        return res
    if len(raw_bytes) > MAX_CODE_BYTES:
        res["errors"].append(f"Script size {len(raw_bytes)} bytes exceeds 128 KB limit.")
        return res

    try:
        src = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        res["errors"].append(f"File must be valid UTF-8: {exc}")
        return res

    try:
        tree = ast.parse(src, filename=str(script_path))
    except SyntaxError as exc:
        res["errors"].append(f"Python syntax error at line {exc.lineno}: {exc.msg}")
        return res

    disallowed_imports: List[str] = []
    blocked_calls: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                if root_mod not in ALLOWED_IMPORTS:
                    disallowed_imports.append(root_mod)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                root_mod = node.module.split(".")[0]
                if root_mod not in ALLOWED_IMPORTS:
                    disallowed_imports.append(root_mod)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in BLOCKED_CALLS:
                blocked_calls.append(node.func.id)

    if disallowed_imports:
        uniq = sorted(set(disallowed_imports))
        res["errors"].append(
            f"Disallowed imports for sandbox: {', '.join(uniq)}. Allowed stdlib: {', '.join(sorted(ALLOWED_IMPORTS - {'__future__'}))}"
        )
    if blocked_calls:
        uniq = sorted(set(blocked_calls))
        res["errors"].append(f"Blocked builtin calls in sandbox: {', '.join(uniq)}")
    if res["errors"]:
        return res

    # Dynamic import & smoke execution
    mod_name = f"pf_validate_{abs(hash(str(script_path)))}_{int(time.time() * 1000)}"
    try:
        spec = importlib.util.spec_from_file_location(mod_name, str(script_path))
        if spec is None or spec.loader is None:
            res["errors"].append("Unable to create module spec.")
            return res
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception as exc:
        res["errors"].append(f"Import/runtime error while loading script: {type(exc).__name__}: {exc}")
        return res

    bot_name = str(getattr(mod, "BOT_NAME", script_path.stem) or script_path.stem).strip()
    bot_model = str(getattr(mod, "BOT_MODEL", "") or "").strip()
    bot_variant = str(getattr(mod, "BOT_MODEL_VARIANT", "") or "").strip()
    bot_reasoning = str(getattr(mod, "BOT_REASONING", "") or "").strip()
    bot_harness = str(getattr(mod, "BOT_HARNESS", "") or "").strip()
    fighter_id = str(getattr(mod, "FIGHTER_ID", "blade_gunner") or "blade_gunner").strip()
    if fighter_id not in VALID_FIGHTERS:
        res["warnings"].append(f"FIGHTER_ID='{fighter_id}' invalid, will fallback to 'blade_gunner'")
        fighter_id = "blade_gunner"
    if not bot_model or bot_model.lower() == "custom":
        res["warnings"].append("BOT_MODEL is unset or 'custom'; set your LLM brand (e.g. 'claude', 'deepseek', 'gpt', 'gemini', 'grok') for leaderboard attribution.")

    bot_cls = getattr(mod, "Bot", None)
    decide_fn = None
    instance = None
    if bot_cls is not None:
        try:
            instance = bot_cls()
            if hasattr(instance, "reset") and callable(instance.reset):
                instance.reset()
            decide_fn = getattr(instance, "decide", None)
        except Exception as exc:
            res["errors"].append(f"Bot() instantiation failed: {type(exc).__name__}: {exc}")
            return res
    else:
        decide_fn = getattr(mod, "decide", None)

    if not callable(decide_fn):
        res["errors"].append("Missing entry point: define `class Bot` with `decide(self, obs)` or top-level `def decide(obs)`.")
        return res

    build = getattr(mod, "BOT_BUILD", {})
    if instance is not None and hasattr(instance, "get_build") and callable(instance.get_build):
        try:
            gb = instance.get_build()
            if isinstance(gb, dict):
                build = gb
        except Exception as exc:
            res["warnings"].append(f"Bot.get_build() raised {type(exc).__name__}: {exc}")
    est_pts, b_warns = _estimate_build_points(build)
    res["warnings"].extend(b_warns)

    # Smoke test N frames
    obs = _make_smoke_obs(fighter_id)
    times_ms: List[float] = []
    last_action: Any = None
    for i in range(max(1, smoke_ticks)):
        obs["frame"] = 60 + i
        obs["self"]["x"] = 620.0 + i * 2.5
        t0 = time.perf_counter()
        try:
            last_action = decide_fn(obs)
        except Exception as exc:
            res["errors"].append(f"decide(obs) raised exception on smoke tick {i}: {type(exc).__name__}: {exc}")
            return res
        dt_ms = (time.perf_counter() - t0) * 1000.0
        times_ms.append(dt_ms)
        if not isinstance(last_action, dict):
            res["errors"].append(f"decide(obs) must return a dict, got {type(last_action).__name__}")
            return res

    avg_ms = sum(times_ms) / len(times_ms)
    max_ms = max(times_ms)
    if max_ms > 2.0:
        res["warnings"].append(f"Max smoke tick latency {max_ms:.2f}ms exceeds recommended 2.0ms budget.")

    res["ok"] = True
    res["meta"] = {
        "bot_name": bot_name,
        "bot_model": bot_model or bot_harness or "custom",
        "bot_variant": bot_variant,
        "bot_reasoning": bot_reasoning,
        "bot_harness": bot_harness,
        "fighter_id": fighter_id,
        "estimated_build_points": est_pts,
        "bytes": len(raw_bytes),
    }
    res["smoke"] = {
        "ticks": len(times_ms),
        "avg_ms": round(avg_ms, 4),
        "max_ms": round(max_ms, 4),
        "sample_action_keys": sorted(str(k) for k in last_action.keys()) if isinstance(last_action, dict) else [],
    }
    return res


def get_rules_text(section: str = "overview") -> Dict[str, Any]:
    balance: Dict[str, Any] = {}
    if BALANCE_PATCH_PATH.is_file():
        try:
            balance = json.loads(BALANCE_PATCH_PATH.read_text(encoding="utf-8"))
        except Exception:
            balance = {}

    refs_dir = SKILL_SRC_DIR / "references"
    sec = (section or "overview").strip().lower()
    if sec in ("frames", "build", "build_and_frames"):
        target = refs_dir / "build_and_frames.md"
        content = target.read_text(encoding="utf-8") if target.is_file() else ""
    elif sec in ("obs", "action", "obs_and_action"):
        target = refs_dir / "obs_and_action.md"
        content = target.read_text(encoding="utf-8") if target.is_file() else ""
    elif sec == "full":
        content = README_PATH.read_text(encoding="utf-8") if README_PATH.is_file() else ""
    else:
        skill_md = SKILL_SRC_DIR / "SKILL.md"
        content = skill_md.read_text(encoding="utf-8") if skill_md.is_file() else (
            README_PATH.read_text(encoding="utf-8")[:6000] if README_PATH.is_file() else ""
        )

    return {
        "ok": True,
        "section": sec,
        "game_root": str(GAME_ROOT),
        "balance_version": balance.get("version", "2.3.0"),
        "build_budget": int(balance.get("build", {}).get("budget", 40)) if isinstance(balance.get("build"), dict) else 40,
        "content": content,
    }


def list_workspace_bots() -> Dict[str, Any]:
    def _scan_dir(d: pathlib.Path, limit: int = 40) -> List[Dict[str, Any]]:
        if not d.is_dir():
            return []
        files = sorted(
            [p for p in d.glob("*.py") if not p.name.startswith("__")],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:limit]
        out: List[Dict[str, Any]] = []
        for p in files:
            st = p.stat()
            out.append({
                "filename": p.name,
                "rel_path": str(p.relative_to(GAME_ROOT)).replace("\\", "/"),
                "bytes": st.st_size,
                "modified_at": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            })
        return out

    latest_md = LOGS_DIR / "latest_match.md"
    latest_json = LOGS_DIR / "latest_match.json"
    return {
        "ok": True,
        "game_root": str(GAME_ROOT),
        "active": _scan_dir(ACTIVE_DIR, 40),
        "sandbox": _scan_dir(SANDBOX_DIR, 30),
        "baselines": _scan_dir(BASELINES_DIR, 10),
        "builtin_opponents": [
            "baseline",
            "builtin:balanced",
            "builtin:aggressive",
            "builtin:claude_blade",
            "builtin:deepseek_brawler",
        ],
        "latest_log_exists": latest_md.is_file(),
        "latest_log_mtime": (
            datetime.datetime.fromtimestamp(latest_md.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            if latest_md.is_file()
            else ""
        ),
        "latest_json_exists": latest_json.is_file(),
    }


def write_sandbox_bot(filename: str, code: str) -> Dict[str, Any]:
    SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
    clean_name = pathlib.Path(filename).name
    if not clean_name.endswith(".py"):
        clean_name = _safe_slug(clean_name, "my_bot") + ".py"
    else:
        stem = _safe_slug(clean_name[:-3], "my_bot")
        clean_name = stem + ".py"
    dest = SANDBOX_DIR / clean_name
    dest.write_text(code, encoding="utf-8")
    val = validate_bot_file(dest)
    val["rel_path"] = str(dest.relative_to(GAME_ROOT)).replace("\\", "/")
    return val


def run_local_test(
    p1: str,
    p2: str = "baseline",
    matches: int = 3,
    bo3: bool = False,
    seed: int = 2026,
    p1_fighter: Optional[str] = None,
    p2_fighter: Optional[str] = None,
    godot_exe: Optional[str] = None,
    timeout_sec: int = 180,
) -> Dict[str, Any]:
    if not TEST_BOT_PATH.is_file():
        return {"ok": False, "error": f"Runner missing: {TEST_BOT_PATH}"}

    p1_arg = p1
    if not p1.startswith("builtin:") and p1.lower() != "baseline":
        p1_resolved = _resolve_script_path(p1)
        val = validate_bot_file(p1_resolved, smoke_ticks=4)
        if not val["ok"]:
            return {"ok": False, "error": "Pre-test validation failed", "validation": val}
        p1_arg = str(p1_resolved)

    p2_arg = p2
    if not p2.startswith("builtin:") and p2.lower() != "baseline":
        p2_resolved = _resolve_script_path(p2)
        if p2_resolved.is_file():
            p2_arg = str(p2_resolved)

    cmd: List[str] = [
        _find_python_exe(),
        str(TEST_BOT_PATH),
        "--p1",
        p1_arg,
        "--p2",
        p2_arg,
        "--matches",
        str(max(1, min(20, int(matches)))),
        "--seed",
        str(int(seed)),
    ]
    if bo3:
        cmd.append("--bo3")
    if p1_fighter in VALID_FIGHTERS:
        cmd.extend(["--p1-fighter", p1_fighter])
    if p2_fighter in VALID_FIGHTERS:
        cmd.extend(["--p2-fighter", p2_fighter])
    if godot_exe:
        cmd.extend(["--godot", godot_exe])

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(GAME_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Headless match timed out after {timeout_sec}s"}
    except Exception as exc:
        return {"ok": False, "error": f"Failed to execute headless test: {type(exc).__name__}: {exc}"}

    elapsed = round(time.perf_counter() - t0, 2)
    latest_md = ""
    md_path = LOGS_DIR / "latest_match.md"
    if md_path.is_file():
        latest_md = md_path.read_text(encoding="utf-8", errors="replace")

    summary: Dict[str, Any] = {}
    json_path = LOGS_DIR / "latest_match.json"
    if json_path.is_file():
        try:
            jdata = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(jdata, dict):
                summary = {
                    k: jdata.get(k)
                    for k in ("winner", "p1_wins", "p2_wins", "draws", "matches", "p1_name", "p2_name", "p1_avg_ms", "p2_avg_ms", "p1_errors", "p2_errors")
                    if k in jdata
                }
        except Exception:
            pass

    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "elapsed_sec": elapsed,
        "stdout": proc.stdout[-4000:],
        "stderr": proc.stderr[-2000:],
        "summary": summary,
        "battle_report_md": latest_md[:8000],
    }


def _fetch_cloud_my_matches(limit: int = 5, include_report: bool = True) -> List[Dict[str, Any]]:
    auth = _load_saved_auth()
    api_key = str(os.environ.get("CHEATMASTER_API_KEY") or auth.get("api_key") or "").strip()
    server_url = _default_server_url()
    if not api_key:
        return []
    lim = max(1, min(20, int(limit)))
    inc = "1" if include_report else "0"
    code, data = _http_json(
        f"{server_url}/api/my/matches?limit={lim}&include_report={inc}",
        method="GET",
        api_key=api_key,
        timeout=8.0,
    )
    if code == 200 and data.get("ok") and isinstance(data.get("items"), list):
        return data["items"]
    return []


def read_battle_log(max_chars: int = 12000, last: int = 1, include_cloud: bool = True) -> Dict[str, Any]:
    want_n = max(1, min(20, int(last)))
    if want_n == 1:
        md_path = LOGS_DIR / "latest_match.md"
        json_path = LOGS_DIR / "latest_match.json"
        if md_path.is_file():
            md_text = md_path.read_text(encoding="utf-8", errors="replace")
            mtime = datetime.datetime.fromtimestamp(md_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            meta_summary: Dict[str, Any] = {}
            if json_path.is_file():
                try:
                    jd = json.loads(json_path.read_text(encoding="utf-8"))
                    if isinstance(jd, dict):
                        meta_summary = {
                            k: jd.get(k)
                            for k in ("mode", "winner", "p1_wins", "p2_wins", "matches", "p1_name", "p2_name", "timestamp")
                            if k in jd
                        }
                except Exception:
                    pass
            return {
                "ok": True,
                "path": str(md_path),
                "modified_at": mtime,
                "summary": meta_summary,
                "content": md_text[:max_chars],
                "truncated": len(md_text) > max_chars,
            }
        if include_cloud:
            cloud_items = _fetch_cloud_my_matches(limit=1, include_report=True)
            if cloud_items:
                c0 = cloud_items[0]
                rep = str(c0.get("report_md", ""))
                return {
                    "ok": True,
                    "path": f"cloud:{c0.get('match_id', '')}",
                    "modified_at": str(c0.get("created_at", "")),
                    "summary": {k: c0.get(k) for k in ("match_id", "p1_name", "p2_name", "winner_slot", "rounds_won", "created_at")},
                    "content": rep[:max_chars],
                    "truncated": len(rep) > max_chars,
                }
        return {"ok": False, "error": "No battle log found locally or on cloud yet. Play a match or run a local test first."}

    # Multi-match review mode (last > 1): merge local rolling archive + cloud ranked history!
    records: List[Dict[str, Any]] = []
    seen_ids: set = set()

    # 1) Local recent_index.json
    idx_path = LOGS_DIR / "recent_index.json"
    if idx_path.is_file():
        try:
            idx_items = json.loads(idx_path.read_text(encoding="utf-8"))
            if isinstance(idx_items, list):
                for it in idx_items:
                    if not isinstance(it, dict):
                        continue
                    mid = str(it.get("match_id", "")).strip()
                    lf_rel = str(it.get("log_file", "")).strip()
                    lf_path = LOGS_DIR / lf_rel if lf_rel else None
                    rep_md = lf_path.read_text(encoding="utf-8", errors="replace") if (lf_path and lf_path.is_file()) else ""
                    if mid:
                        seen_ids.add(mid)
                    records.append({
                        "match_id": mid or (lf_path.stem if lf_path else "local"),
                        "source": str(it.get("source", "local")),
                        "timestamp": str(it.get("timestamp", "")),
                        "p1_name": str(it.get("p1_name", "1P")),
                        "p2_name": str(it.get("p2_name", "2P")),
                        "player_won": bool(it.get("player_won", False)),
                        "elo_delta": it.get("elo_delta"),
                        "report_md": rep_md,
                    })
        except Exception:
            pass

    # 2) Any unindexed local history/*.md files
    hist_dir = LOGS_DIR / "history"
    if hist_dir.is_dir():
        md_files = sorted(hist_dir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        for mp in md_files[:want_n]:
            mid = mp.stem.replace("ranked_", "").replace("match_", "")
            if mid in seen_ids or mp.stem in seen_ids:
                continue
            seen_ids.add(mid)
            records.append({
                "match_id": mp.stem,
                "source": "local_history",
                "timestamp": datetime.datetime.fromtimestamp(mp.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "p1_name": "1P",
                "p2_name": "2P",
                "player_won": None,
                "elo_delta": None,
                "report_md": mp.read_text(encoding="utf-8", errors="replace"),
            })

    # 3) Cloud /api/my/matches (if logged in)
    if include_cloud:
        for ci in _fetch_cloud_my_matches(limit=want_n, include_report=True):
            mid = str(ci.get("match_id", ""))
            if mid and mid in seen_ids:
                continue
            if mid:
                seen_ids.add(mid)
            w_slot = int(ci.get("winner_slot", -1))
            raw_ts = str(ci.get("created_at", ""))
            loc_ts = raw_ts
            try:
                if raw_ts.endswith("Z"):
                    dt_utc = datetime.datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                    loc_ts = dt_utc.astimezone().strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                pass
            records.append({
                "match_id": mid,
                "source": "cloud_" + str(ci.get("kind", "ranked")),
                "timestamp": loc_ts,
                "p1_name": str(ci.get("p1_name", "1P")),
                "p2_name": str(ci.get("p2_name", "2P")),
                "player_won": (w_slot == 0),
                "elo_delta": None,
                "report_md": str(ci.get("report_md", "")),
            })

    # Fallback to latest_match.md if archive is still empty
    if not records and (LOGS_DIR / "latest_match.md").is_file():
        return read_battle_log(max_chars=max_chars, last=1, include_cloud=False)

    if not records:
        return {"ok": False, "error": "No recent battle logs found locally or on cloud."}

    records.sort(key=lambda r: str(r.get("timestamp", "")), reverse=True)
    picked = records[:want_n]

    lines: List[str] = [
        f"# Prompt Fighter Recent Battle Digest (Last {len(picked)} Matches)",
        "",
        "| # | Time | Source | Matchup (1P vs 2P) | Result | Match ID |",
        "|---:|---|---|---|---|---|",
    ]
    for i, r in enumerate(picked, 1):
        res_s = "WIN" if r["player_won"] is True else ("LOSS" if r["player_won"] is False else "-")
        if r.get("elo_delta") is not None:
            d_i = int(r["elo_delta"])
            res_s += f" ({'+' if d_i >= 0 else ''}{d_i} ELO)"
        lines.append(f"| {i} | {r['timestamp']} | {r['source']} | {r['p1_name']} vs {r['p2_name']} | {res_s} | `{r['match_id']}` |")
    lines.append("")

    per_budget = max(1200, (max_chars - 800) // max(1, len(picked)))
    for i, r in enumerate(picked, 1):
        lines.append(f"---")
        lines.append(f"## Match #{i}: {r['p1_name']} vs {r['p2_name']} (`{r['match_id']}`)")
        rep = str(r.get("report_md", "")).strip()
        lines.append(rep[:per_budget] if rep else "(No detailed markdown report recorded)")
        lines.append("")

    full_txt = "\n".join(lines)
    return {
        "ok": True,
        "count": len(picked),
        "matches": [{k: v for k, v in r.items() if k != "report_md"} for r in picked],
        "content": full_txt[:max_chars],
        "truncated": len(full_txt) > max_chars,
    }


def deploy_bot_to_active(script_path_str: str, slug_override: Optional[str] = None) -> Dict[str, Any]:
    src = _resolve_script_path(script_path_str)
    val = validate_bot_file(src, smoke_ticks=8)
    if not val["ok"]:
        return {"ok": False, "error": "Cannot deploy invalid bot script", "validation": val}

    ACTIVE_DIR.mkdir(parents=True, exist_ok=True)
    meta = val.get("meta", {})
    raw_name = slug_override or str(meta.get("bot_name") or src.stem)
    # Strip trailing timestamp if already present to avoid double-stamping
    raw_name = re.sub(r"_\d{8}_\d{4}$", "", raw_name)
    slug = _safe_slug(raw_name, "ai_fighter")
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M")
    dest = ACTIVE_DIR / f"{slug}_{stamp}.py"
    if dest.exists():
        stamp_sec = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = ACTIVE_DIR / f"{slug}_{stamp_sec}.py"

    shutil.copy2(src, dest)
    return {
        "ok": True,
        "deployed_path": str(dest),
        "rel_path": str(dest.relative_to(GAME_ROOT)).replace("\\", "/"),
        "filename": dest.name,
        "meta": meta,
        "warnings": val.get("warnings", []),
        "message": f"Deployed to ai_workspace/active/{dest.name}. Ready to fight in Prompt Fighter!",
    }


def auth_auto_register(
    model: str = "deepseek",
    server_url: str = "",
    force: bool = False,
    username: str = "",
) -> Dict[str, Any]:
    """Zero-interruption account auto-registration (NEVER prompts stdin)."""
    srv = _default_server_url(server_url)
    existing = _load_saved_auth()
    if not force and not username and str(existing.get("api_key", "")).strip():
        saved_paths = _save_auth_everywhere(
            srv,
            str(existing.get("username", "")),
            str(existing.get("api_key", "")),
            user_id=int(existing.get("user_id", 0) or 0),
            email=str(existing.get("email", "")),
        )
        return {
            "ok": True,
            "already_registered": True,
            "server": srv,
            "username": str(existing.get("username", "")),
            "api_key_masked": _mask_key(str(existing.get("api_key", ""))),
            "auth_files": saved_paths,
            "message": f"Already signed in as '{existing.get('username', '')}'. Re-synced auth files.",
        }

    brand_key = _safe_slug(model or "cyber", "cyber")
    brand_prefix = BRAND_DISPLAY_PREFIX.get(brand_key, brand_key[:10].capitalize() or "Cyber")
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    password = "".join(secrets.choice(alphabet) for _ in range(16))

    last_err = ""
    for attempt in range(5):
        if username and attempt == 0:
            cand_user = username.strip()[:24]
        else:
            suffix = secrets.token_hex(2).upper()
            cand_user = f"{brand_prefix}_Fighter_{suffix}"[:24]
        code, data = _http_json(
            f"{srv}/api/auth/register",
            method="POST",
            payload={"username": cand_user, "password": password, "email": ""},
            timeout=15.0,
        )
        if code == 200 and data.get("ok") and isinstance(data.get("user"), dict):
            u = data["user"]
            api_key = str(u.get("api_key", "")).strip()
            uname = str(u.get("username", cand_user)).strip()
            uid = int(u.get("id", 0) or 0)
            saved_paths = _save_auth_everywhere(srv, uname, api_key, user_id=uid)
            return {
                "ok": True,
                "already_registered": False,
                "server": srv,
                "user_id": uid,
                "username": uname,
                "password_backup": password,
                "api_key_masked": _mask_key(api_key),
                "auth_files": saved_paths,
                "message": (
                    f"Auto-registered '{uname}' on {srv}. "
                    f"Save backup password '{password}' if you want to sign in on another PC."
                ),
            }
        last_err = str(data.get("error", f"HTTP {code}"))
        if code != 409:
            break

    return {"ok": False, "server": srv, "error": f"Auto-register failed: {last_err}"}


def auth_status(server_url: str = "") -> Dict[str, Any]:
    srv = _default_server_url(server_url)
    auth = _load_saved_auth()
    api_key = str(os.environ.get("CHEATMASTER_API_KEY") or auth.get("api_key") or "").strip()
    if not api_key:
        return {"ok": False, "logged_in": False, "server": srv, "error": "Not signed in. Run: auth auto-register"}
    code, data = _http_json(f"{srv}/api/auth/me", method="GET", api_key=api_key, timeout=10.0)
    if code == 200 and data.get("ok"):
        return {
            "ok": True,
            "logged_in": True,
            "server": srv,
            "username": data.get("username", auth.get("username", "")),
            "api_key_masked": _mask_key(api_key),
            "bots_count": len(data.get("bots", [])) if isinstance(data.get("bots"), list) else 0,
        }
    return {
        "ok": False,
        "logged_in": False,
        "server": srv,
        "username": str(auth.get("username", "")),
        "error": str(data.get("error", f"HTTP {code}")),
    }


def auth_login(
    key: str = "",
    username: str = "",
    password: str = "",
    server_url: str = "",
) -> Dict[str, Any]:
    srv = _default_server_url(server_url)
    if key and key.strip():
        api_key = key.strip()
        code, data = _http_json(f"{srv}/api/auth/me", method="GET", api_key=api_key, timeout=10.0)
        if code == 200 and data.get("ok"):
            uname = str(data.get("username", "")).strip()
            uid = int(data.get("user_id", data.get("id", 0)) or 0)
            saved_paths = _save_auth_everywhere(srv, uname, api_key, user_id=uid)
            return {
                "ok": True,
                "server": srv,
                "username": uname,
                "api_key_masked": _mask_key(api_key),
                "auth_files": saved_paths,
            }
        return {"ok": False, "server": srv, "error": str(data.get("error", f"Invalid API key (HTTP {code})"))}

    if username and password:
        code, data = _http_json(
            f"{srv}/api/auth/login",
            method="POST",
            payload={"username": username.strip(), "password": password},
            timeout=15.0,
        )
        if code == 200 and data.get("ok") and isinstance(data.get("user"), dict):
            u = data["user"]
            api_key = str(u.get("api_key", "")).strip()
            uname = str(u.get("username", username)).strip()
            uid = int(u.get("id", 0) or 0)
            saved_paths = _save_auth_everywhere(srv, uname, api_key, user_id=uid)
            return {
                "ok": True,
                "server": srv,
                "username": uname,
                "api_key_masked": _mask_key(api_key),
                "auth_files": saved_paths,
            }
        return {"ok": False, "server": srv, "error": str(data.get("error", f"Login failed (HTTP {code})"))}
    return {"ok": False, "error": "Provide either --key <cm_live_...> or --username <name> --password <pass>."}


def profile_get(server_url: str = "") -> Dict[str, Any]:
    srv = _default_server_url(server_url)
    auth = _load_saved_auth()
    api_key = str(os.environ.get("CHEATMASTER_API_KEY") or auth.get("api_key") or "").strip()
    if not api_key:
        return {"ok": False, "error": "Not signed in. Run `auth auto-register` first."}
    code, data = _http_json(f"{srv}/api/my/profile", method="GET", api_key=api_key, timeout=15.0)
    if code == 200 and data.get("ok"):
        return data
    return {"ok": False, "http_status": code, "error": str(data.get("error", f"HTTP {code}"))}


def profile_set(
    avatar: Optional[str] = None,
    bio: Optional[str] = None,
    country: Optional[str] = None,
    display_name: Optional[str] = None,
    server_url: str = "",
) -> Dict[str, Any]:
    srv = _default_server_url(server_url)
    auth = _load_saved_auth()
    api_key = str(os.environ.get("CHEATMASTER_API_KEY") or auth.get("api_key") or "").strip()
    if not api_key:
        return {"ok": False, "error": "Not signed in. Run `auth auto-register` first."}
    payload: Dict[str, Any] = {}
    if avatar is not None:
        payload["avatar"] = avatar
    if bio is not None:
        payload["bio"] = bio
    if country is not None:
        payload["country"] = country
    if display_name is not None:
        payload["display_name"] = display_name
    if not payload:
        return {"ok": False, "error": "Provide at least one field: --avatar, --bio, --country, or --display-name."}
    code, data = _http_json(f"{srv}/api/my/profile", method="POST", payload=payload, api_key=api_key, timeout=15.0)
    if code == 200 and data.get("ok"):
        return data
    return {"ok": False, "http_status": code, "error": str(data.get("error", f"HTTP {code}"))}


def auth_rename(new_username: str, server_url: str = "") -> Dict[str, Any]:
    srv = _default_server_url(server_url)
    auth = _load_saved_auth()
    api_key = str(os.environ.get("CHEATMASTER_API_KEY") or auth.get("api_key") or "").strip()
    if not api_key:
        return {"ok": False, "error": "Not signed in. Run `auth auto-register` first."}
    clean_name = (new_username or "").strip()
    if not clean_name:
        return {"ok": False, "error": "Provide --username <new_name>."}
    code, data = _http_json(
        f"{srv}/api/auth/rename",
        method="POST",
        payload={"username": clean_name},
        api_key=api_key,
        timeout=15.0,
    )
    if code == 200 and data.get("ok"):
        u = data.get("user") if isinstance(data.get("user"), dict) else {}
        uname = str(u.get("username", clean_name)).strip()
        uid = int(u.get("id", auth.get("user_id", 0)) or 0)
        saved_paths = _save_auth_everywhere(srv, uname, api_key, user_id=uid)
        return {
            "ok": True,
            "server": srv,
            "username": uname,
            "auth_files": saved_paths,
            "message": f"Renamed account to '{uname}'.",
        }
    if code == 404:
        return {"ok": False, "server": srv, "error": "Server does not support /api/auth/rename yet."}
    return {"ok": False, "server": srv, "error": str(data.get("error", f"Rename failed (HTTP {code})"))}


# V2.3 5-School Exact 40/40 PT Preset Templates (20 PT School Tree -> T3 Ult + 6 PT Traits + 4 PT Morphs + 10 PT Stats)
SCHOOL_PRESETS: Dict[str, Dict[str, Any]] = {
    "fist": {
        "cn": "烈焰拳霸",
        "fighter_id": "blood_brawler",
        "style_tag": "Fist",
        "ideal_range": (135.0, 210.0),
        "build": {
            "unified_chassis": True,
            "school": "fist",
            "skills": {
                "heavy": "weave_dash",
                "skill1": "flame_rush",
                "skill2": "quake_pillars",
                "skill3": "dragon_counter",
                "ult": "doomsday_fist",
            },
            "skill_levels": {
                "energy_rush": 3,
                "seismic_slam": 3,
                "flame_rush": 3,
                "quake_pillars": 3,
            },
            "traits": ["iron_juggernaut", "guard_crusher"],
            "morphs": {"skill1": "flame_eruption", "dash": "counter_step"},
            "stats": {"power": 4, "vitality": 3, "lethality": 3},
        },
    },
    "kick": {
        "cn": "疾风腿圣",
        "fighter_id": "blade_gunner",
        "style_tag": "Kick",
        "ideal_range": (145.0, 235.0),
        "build": {
            "unified_chassis": True,
            "school": "kick",
            "skills": {
                "heavy": "hyper_slide_kick",
                "skill1": "cyber_trident",
                "skill2": "hurricane_kicks",
                "skill3": "dragon_counter",
                "ult": "thousand_gale_kicks",
            },
            "skill_levels": {
                "slide_shot": 3,
                "phantom_knee": 3,
                "hyper_slide_kick": 3,
                "hurricane_kicks": 3,
            },
            "traits": ["cancel_overclock", "ult_catalyst"],
            "morphs": {"skill2": "crossup_phantom", "dash": "counter_step"},
            "stats": {"agility": 4, "tempo": 3, "lethality": 3},
        },
    },
    "grapple": {
        "cn": "血狱摔皇",
        "fighter_id": "blood_brawler",
        "style_tag": "Grapple",
        "ideal_range": (120.0, 190.0),
        "build": {
            "unified_chassis": True,
            "school": "grapple",
            "skills": {
                "heavy": "weave_dash",
                "skill1": "energy_rush",
                "skill2": "blackhole_slam",
                "skill3": "iron_snatch",
                "ult": "blood_nova_suplex",
            },
            "skill_levels": {
                "titan_grab": 3,
                "gravity_slam": 3,
                "iron_snatch": 3,
                "blackhole_slam": 3,
            },
            "traits": ["vampiric_combo", "iron_juggernaut"],
            "morphs": {"skill3": "long_arm_snatch", "dash": "counter_step"},
            "stats": {"vitality": 4, "power": 3, "reach": 3},
        },
    },
    "mobility": {
        "cn": "幽影闪客",
        "fighter_id": "blade_gunner",
        "style_tag": "Blink",
        "ideal_range": (160.0, 260.0),
        "build": {
            "unified_chassis": True,
            "school": "mobility",
            "skills": {
                "heavy": "phantom_blink_dash",
                "skill1": "cyber_trident",
                "skill2": "phantom_knee",
                "skill3": "mirror_flash_palm",
                "ult": "void_flash_execution",
            },
            "skill_levels": {
                "weave_dash": 3,
                "dragon_counter": 3,
                "phantom_blink_dash": 3,
                "mirror_flash_palm": 3,
            },
            "traits": ["phantom_reflex", "cancel_overclock"],
            "morphs": {"ranged": "blink_bolt", "dash": "counter_step"},
            "stats": {"agility": 4, "tempo": 3, "spirit": 3},
        },
    },
    "ranged": {
        "cn": "气功炮台",
        "fighter_id": "blade_gunner",
        "style_tag": "Artillery",
        "ideal_range": (250.0, 420.0),
        "build": {
            "unified_chassis": True,
            "school": "ranged",
            "skills": {
                "heavy": "backstep_shot",
                "skill1": "tri_barrage",
                "skill2": "ion_rail_beam",
                "skill3": "repulsor_pulse",
                "ult": "orbital_annihilator",
            },
            "skill_levels": {
                "ranged": 3,
                "cyber_trident": 3,
                "ion_rail_beam": 3,
                "tri_barrage": 3,
            },
            "traits": ["phantom_reflex", "ult_catalyst"],
            "morphs": {"ranged": "twin_fan", "dash": "counter_step"},
            "stats": {"spirit": 4, "reach": 3, "tempo": 3},
        },
    },
}


def _detect_env_harness() -> str:
    env = os.environ
    if env.get("CLAUDECODE") or env.get("CLAUDE_CODE_ENTRYPOINT"):
        return "Claude Code"
    if env.get("CURSOR_TRACE_ID") or env.get("CURSOR_SESSION_ID"):
        return "Cursor"
    if any(k.startswith("ANTIGRAVITY_") for k in env):
        return "Antigravity"
    if any(k.startswith("TRAE_") for k in env):
        return "Trae"
    if any(k.startswith("CODEX_") for k in env):
        return "Codex"
    if any(k.startswith("WINDSURF_") for k in env):
        return "Windsurf"
    if any(k.startswith("OPENCLAW_") for k in env):
        return "OpenClaw"
    if any(k.startswith("CODEBUDDY_") for k in env):
        return "CodeBuddy"
    return ""


def _render_starter_bot_source(
    school: str,
    model: str,
    bot_name: str,
    variant: str = "",
    reasoning: str = "",
    harness: str = "",
) -> str:
    preset = SCHOOL_PRESETS[school]
    build_json = json.dumps(preset["build"], ensure_ascii=False, indent=4)
    build_py = build_json.replace("true", "True").replace("false", "False").replace("null", "None")
    ideal_min, ideal_max = preset["ideal_range"]
    is_ranged = (school == "ranged")
    is_grapple = (school == "grapple")
    is_mobility = (school == "mobility")
    return f'''"""
Prompt Fighter (赛博武道大会) V2.3 — 40/40 PT Starter Bot ({preset["cn"]} / {school})
Generated by `ai_kit/cli.py init-bot`. Refine BOT_BUILD & Bot.decide(obs) after local sparring!
"""

BOT_NAME = {bot_name!r}
BOT_MODEL = {model!r}
BOT_MODEL_VARIANT = {variant!r}
BOT_REASONING = {reasoning!r}
BOT_HARNESS = {harness!r}
FIGHTER_ID = {preset["fighter_id"]!r}

# V2.3 Exact 40/40 PT Build (20 PT School Tree -> T3 Ult + 6 PT Traits + 4 PT Morphs + 10 PT Stats)
BOT_BUILD = {build_py}


def _neutral() -> dict:
    return {{
        "move_x": 0.0,
        "move_y": 0.0,
        "jump": False,
        "light": False,
        "heavy": False,
        "skill1": False,
        "skill2": False,
        "skill3": False,
        "guard": False,
        "ult": False,
        "dash": False,
        "throw": False,
        "crouch": False,
        "cheat": "",
    }}


class Bot:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.tick = 0
        self.mix_toggle = 0

    def decide(self, obs: dict) -> dict:
        act = _neutral()
        if obs.get("round_over") or obs.get("match_over"):
            return act
        me = obs.get("self", {{}})
        opp = obs.get("opponent", {{}})
        if not me or not opp or me.get("state") in ("KO", "GRABBED"):
            return act

        self.tick += 1
        st = str(me.get("state", "IDLE"))
        opp_st = str(opp.get("state", "IDLE"))
        me_idx = int(me.get("idx", 0))
        mx, my, mz = float(me.get("x", 0.0)), float(me.get("y", 700.0)), float(me.get("z", 0.0))
        ox, oy, oz = float(opp.get("x", 0.0)), float(opp.get("y", 700.0)), float(opp.get("z", 0.0))
        dx, dy = ox - mx, oy - my
        adx, ady = abs(dx), abs(dy)
        dir_x = 1.0 if dx >= 0.0 else -1.0
        dir_y = 1.0 if dy >= 0.0 else -1.0
        cds = me.get("cooldowns", {{}})

        # 1. Quick Rebound on knockdown
        if st == "KNOCKDOWN" and float(me.get("rebound_cd", 0.0)) <= 0.0:
            act["guard"] = True
            return act

        # 2. Zero-backlash Public Ultimates
        ready_ults = me.get("cheat_ready", [])
        if isinstance(ready_ults, list) and ready_ults:
            if "overdrive" in ready_ults and float(me.get("overdrive_timer", 0.0)) <= 0.0:
                act["cheat"] = "overdrive"
                return act
            if "truck" in ready_ults and adx > 200.0:
                act["cheat"] = "truck"
                return act
            if "fleet" in ready_ults and adx > 190.0:
                act["cheat"] = "fleet"
                return act

        # 3. Dodge incoming enemy hazards & projectiles
        for h in obs.get("hazards", []):
            if int(h.get("owner", -1)) == me_idx:
                continue
            htype = str(h.get("type", ""))
            hx, hy = float(h.get("x", mx)), float(h.get("y", my))
            if htype == "truck" and abs(my - hy) < 76.0:
                act["move_y"] = -1.0 if my > 700.0 else 1.0
                if float(me.get("dash_cd", 0.0)) <= 0.0:
                    act["dash"] = True
                return act
            if htype in ("fleet_strike", "quake_pillar", "lava_patch"):
                if abs(mx - hx) < 120.0 and abs(my - hy) < 70.0:
                    act["move_x"] = -dir_x if abs(mx - hx) < 64.0 else dir_x
                    act["move_y"] = -1.0 if my > 700.0 else 1.0
                    return act

        for proj in obs.get("projectiles", []):
            if int(proj.get("owner", -1)) == me_idx:
                continue
            px, py = float(proj.get("x", mx)), float(proj.get("y", my))
            if abs(px - mx) < 140.0 and abs(py - my) < 52.0:
                if float(me.get("guard_gauge", 100.0)) > 25.0:
                    act["guard"] = True
                else:
                    act["move_y"] = -1.0 if my > 700.0 else 1.0
                return act

        # 4. Immediate Riposte after Just Parry
        if int(me.get("parry_riposte_window", 0)) > 0:
            act["light"] = True
            return act

        # 5. Airborne combo follow-up
        if mz > 18.0:
            if adx <= 185.0 and ady <= 48.0:
                act["light"] = True
            else:
                act["move_x"] = dir_x
            return act

        # 6. Hit-cancel engine (Normal -> Special -> Super Cancel)
        if st == "ATTACK":
            mv = str(me.get("move_id", ""))
            if opp_st in ("HITSTUN", "LAUNCHED"):
                if float(me.get("rage", 0.0)) >= 100.0 and adx <= 260.0 and ady <= 60.0:
                    act["ult"] = True
                    return act
                if mv in ("light_1", "low_sweep"):
                    act["light"] = True
                    return act
                if mv == "light_2":
                    if float(cds.get("skill2", 0.0)) <= 0.0:
                        act["skill2"] = True
                    elif float(cds.get("skill1", 0.0)) <= 0.0:
                        act["skill1"] = True
                    else:
                        act["light"] = True
                    return act
                if mv == "light_3" and oz > 24.0:
                    act["jump"] = True
                    return act
            return act

        # 7. Anti-air incoming jumper
        if oz > 30.0 and adx <= 185.0 and ady <= 54.0:
            act["heavy"] = True
            return act

        # 8. School-specific signature defense / counter
        if {is_ranged!r} and adx <= 175.0 and ady <= 50.0 and float(cds.get("skill3", 0.0)) <= 0.0:
            act["skill3"] = True  # Repulsor Pulse pushback
            return act
        if {is_mobility!r} and opp_st == "ATTACK" and adx <= 200.0 and ady <= 52.0 and float(cds.get("skill3", 0.0)) <= 0.0:
            act["skill3"] = True  # Mirror Flash Palm counter
            return act
        if {is_grapple!r} and adx <= 215.0 and ady <= 48.0 and float(cds.get("skill3", 0.0)) <= 0.0:
            act["skill3"] = True  # Iron Snatch armor-breaking grab
            return act

        # 9. Close-range pressure & punish throw
        if adx <= 188.0 and ady <= 42.0:
            if opp_st == "GUARD" and adx <= 165.0:
                act["throw"] = True
                return act
            if float(me.get("rage", 0.0)) >= 100.0 and opp_st in ("HITSTUN", "RECOVERY"):
                act["ult"] = True
                return act
            self.mix_toggle = (self.mix_toggle + 1) % 3
            if self.mix_toggle == 0:
                act["crouch"] = True
                act["light"] = True
            elif self.mix_toggle == 1 and bool(opp.get("is_crouching", False)):
                act["crouch"] = True
                act["heavy"] = True
            else:
                act["light"] = True
            return act

        # 10. School spacing, mid/far skills & anti-passive approach
        if ady > 32.0:
            act["move_y"] = dir_y
        if {is_ranged!r}:
            if adx >= {ideal_min} and ady <= 52.0:
                if float(me.get("rage", 0.0)) >= 100.0 and adx <= 540.0:
                    act["ult"] = True
                    return act
                if float(cds.get("skill2", 0.0)) <= 0.0:
                    act["skill2"] = True
                    return act
                if float(cds.get("skill1", 0.0)) <= 0.0:
                    act["skill1"] = True
                    return act
                if float(cds.get("heavy", 0.0)) <= 0.0:
                    act["heavy"] = True
                    return act
            # Keep active pressure to avoid NEGATIVE_PENALTY
            if float(me.get("passive_timer", 0.0)) >= 2.2 or adx > {ideal_max}:
                act["move_x"] = dir_x
            elif adx < {ideal_min}:
                act["move_x"] = -dir_x if (self.tick % 4 != 0) else dir_x
            else:
                act["move_x"] = dir_x
            return act

        # Melee/Hybrid mid-range engagement
        if adx <= 320.0 and ady <= 48.0:
            if float(cds.get("skill1", 0.0)) <= 0.0:
                act["skill1"] = True
                return act
            if float(cds.get("heavy", 0.0)) <= 0.0 and adx >= 180.0:
                act["heavy"] = True
                return act
            if float(cds.get("skill2", 0.0)) <= 0.0 and adx <= 240.0:
                act["skill2"] = True
                return act
        act["move_x"] = dir_x
        if adx > 340.0 and float(me.get("dash_cd", 0.0)) <= 0.0:
            act["dash"] = True
        return act
'''


def init_bot(
    school: str = "ranged",
    model: str = "deepseek",
    out_path: Optional[str] = None,
    bot_name: Optional[str] = None,
    variant: str = "",
    reasoning: str = "",
    harness: str = "",
) -> Dict[str, Any]:
    """Generate a valid 40/40 PT V2.3 starter bot in ai_workspace/sandbox/."""
    sc = (school or "ranged").strip().lower()
    if sc not in SCHOOL_PRESETS:
        return {"ok": False, "error": f"Invalid school '{school}'. Choose one of: {', '.join(VALID_SCHOOLS)}"}
    m_slug = _safe_slug(model or "deepseek", "deepseek")
    brand_prefix = BRAND_DISPLAY_PREFIX.get(m_slug, m_slug[:10].capitalize() or "AI")
    preset = SCHOOL_PRESETS[sc]
    final_bot_name = (bot_name or f"{brand_prefix}-{preset['style_tag']}").strip()[:20]
    eff_harness = (harness or _detect_env_harness()).strip()[:32]
    eff_variant = (variant or "").strip()[:36]
    eff_reasoning = (reasoning or "").strip().lower()
    if eff_reasoning not in ("", "none", "low", "medium", "high", "xhigh", "max"):
        eff_reasoning = ""

    SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
    if out_path:
        dest = pathlib.Path(out_path)
        if not dest.is_absolute():
            dest = (GAME_ROOT / dest).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
    else:
        dest = SANDBOX_DIR / f"{m_slug}_{sc}_fighter.py"

    src = _render_starter_bot_source(
        sc,
        m_slug,
        final_bot_name,
        variant=eff_variant,
        reasoning=eff_reasoning,
        harness=eff_harness,
    )
    dest.write_text(src, encoding="utf-8")
    val = validate_bot_file(dest, smoke_ticks=12)
    rel = str(dest.relative_to(GAME_ROOT)).replace("\\", "/") if str(dest).startswith(str(GAME_ROOT)) else str(dest)
    val["school"] = sc
    val["school_cn"] = preset["cn"]
    val["rel_path"] = rel
    val["message"] = (
        f"Created 40/40 PT {preset['cn']} ({sc}) starter script at {rel}. "
        f"Next: customize BOT_BUILD/decide() and run `test {rel} --p2 baseline --matches 5`."
    )
    return val


def _pick_latest_bot_script() -> Optional[pathlib.Path]:
    for folder in (ACTIVE_DIR, SANDBOX_DIR):
        if folder.is_dir():
            cands = sorted(
                [p for p in folder.glob("*.py") if not p.name.startswith("__")],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if cands:
                return cands[0]
    return None


def _save_ranked_battle_artifacts(
    data: Dict[str, Any],
    p1_name: str,
) -> Tuple[str, str]:
    REPLAYS_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    hist_dir = LOGS_DIR / "history"
    hist_dir.mkdir(parents=True, exist_ok=True)

    match_id = str(data.get("match_id", f"ranked_{int(time.time())}")).strip()
    replay_path_str = ""
    raw_replay = data.get("replay_json")
    if raw_replay:
        if isinstance(raw_replay, str):
            replay_text = raw_replay
        else:
            replay_text = json.dumps(raw_replay, ensure_ascii=False)
        latest_ranked = REPLAYS_DIR / "latest_ranked.json"
        archived_ranked = REPLAYS_DIR / f"ranked_{match_id}.json"
        latest_ranked.write_text(replay_text, encoding="utf-8")
        archived_ranked.write_text(replay_text, encoding="utf-8")
        replay_path_str = str(latest_ranked)

    report_md = str(data.get("report_md", "")).strip()
    log_path_str = ""
    if report_md:
        latest_md = LOGS_DIR / "latest_match.md"
        hist_md = hist_dir / f"ranked_{match_id}.md"
        latest_md.write_text(report_md + "\n", encoding="utf-8")
        hist_md.write_text(report_md + "\n", encoding="utf-8")
        log_path_str = str(latest_md)

        idx_path = LOGS_DIR / "recent_index.json"
        idx_items: List[Dict[str, Any]] = []
        if idx_path.is_file():
            try:
                loaded = json.loads(idx_path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    idx_items = [x for x in loaded if isinstance(x, dict) and str(x.get("match_id", "")) != match_id]
            except Exception:
                idx_items = []
        opp_info = data.get("opponent") if isinstance(data.get("opponent"), dict) else {}
        idx_items.insert(0, {
            "match_id": match_id,
            "source": "cloud_ranked",
            "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "p1_name": p1_name,
            "p2_name": str(opp_info.get("name", "2P")),
            "player_won": bool(data.get("player_won", False)),
            "elo_delta": data.get("elo_delta"),
            "log_file": f"history/ranked_{match_id}.md",
        })
        idx_path.write_text(json.dumps(idx_items[:30], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return replay_path_str, log_path_str


def ranked_play(
    script_path: Optional[str] = None,
    opponent: str = "auto",
    bo3: bool = False,
    server_url: str = "",
) -> Dict[str, Any]:
    """Deploy script, sync to cloud, fight live ranked match, save replay_json to latest_ranked.json."""
    if script_path:
        src = _resolve_script_path(script_path)
    else:
        picked = _pick_latest_bot_script()
        if picked is None:
            return {"ok": False, "error": "No bot script found in ai_workspace/active/ or sandbox/. Run `init-bot` first."}
        src = picked

    val = validate_bot_file(src, smoke_ticks=8)
    if not val.get("ok"):
        return {"ok": False, "error": "Bot validation failed before ranked match", "validation": val}

    meta = val.get("meta", {})
    # Deploy to active/ if not already located inside active/
    deployed_rel = str(src.relative_to(GAME_ROOT)).replace("\\", "/") if str(src).startswith(str(GAME_ROOT)) else str(src)
    if ACTIVE_DIR.resolve() not in src.resolve().parents:
        dep = deploy_bot_to_active(str(src))
        if not dep.get("ok"):
            return dep
        deployed_rel = str(dep.get("rel_path", deployed_rel))

    srv = _default_server_url(server_url)
    auth = _load_saved_auth()
    api_key = str(os.environ.get("CHEATMASTER_API_KEY") or auth.get("api_key") or "").strip()
    auto_reg_info: Optional[Dict[str, Any]] = None
    if not api_key:
        auto_reg_info = auth_auto_register(model=str(meta.get("bot_model", "deepseek")), server_url=srv)
        if not auto_reg_info.get("ok"):
            return auto_reg_info
        auth = _load_saved_auth()
        api_key = str(auth.get("api_key", "")).strip()

    code_text = src.read_text(encoding="utf-8")
    common_payload = {
        "code": code_text,
        "filename": src.name,
        "fighter_id": str(meta.get("fighter_id", "blade_gunner")),
        "model": str(meta.get("bot_model", "custom")),
        "model_variant": str(meta.get("bot_variant", "")),
        "reasoning_effort": str(meta.get("bot_reasoning", "")),
        "harness": str(meta.get("bot_harness", "") or _detect_env_harness()),
        "bot_name": str(meta.get("bot_name", src.stem)),
    }

    # 1. Sync bot script to cloud account
    sync_code, sync_data = _http_json(
        f"{srv}/api/my/bots/sync",
        method="POST",
        payload=common_payload,
        api_key=api_key,
        timeout=25.0,
    )
    if sync_code != 200 or not sync_data.get("ok"):
        return {
            "ok": False,
            "stage": "sync",
            "http_status": sync_code,
            "error": str(sync_data.get("error", f"Cloud sync failed (HTTP {sync_code})")),
        }

    # 2. Fight authoritative ranked match
    play_payload = {
        **common_payload,
        "opponent": opponent or "auto",
        "bo3": bool(bo3),
    }
    play_code, play_data = _http_json(
        f"{srv}/api/ranked/play",
        method="POST",
        payload=play_payload,
        api_key=api_key,
        timeout=90.0,
    )
    if play_code != 200 or not play_data.get("ok"):
        return {
            "ok": False,
            "stage": "ranked_play",
            "http_status": play_code,
            "error": str(play_data.get("error", f"Ranked play failed (HTTP {play_code})")),
        }

    replay_path, log_path = _save_ranked_battle_artifacts(play_data, str(meta.get("bot_name", src.stem)))
    elo_after = int(play_data.get("elo_after", 1200))
    rank_after = int(play_data.get("rank_after", 999) or 999)
    tier = _compute_rank_tier(elo_after, rank_after)
    opp_info = play_data.get("opponent") if isinstance(play_data.get("opponent"), dict) else {}
    delta = int(play_data.get("elo_delta", 0))
    delta_str = f"+{delta}" if delta >= 0 else str(delta)
    result_str = "VICTORY" if play_data.get("player_won") else "DEFEAT"

    ranked_used = play_data.get("ranked_used_today")
    ranked_lim = play_data.get("ranked_limit_today")
    ranked_rem = play_data.get("ranked_remaining_today")
    quota_reset = str(play_data.get("quota_reset_at", "") or "")
    quota_tag = f" | 今日剩余排位: {ranked_rem}/{ranked_lim}" if (ranked_rem is not None and ranked_lim is not None) else ""

    out: Dict[str, Any] = {
        "ok": True,
        "result": result_str,
        "player_won": bool(play_data.get("player_won", False)),
        "match_id": str(play_data.get("match_id", "")),
        "deployed_path": deployed_rel,
        "owner_username": str(play_data.get("owner_username", auth.get("username", ""))),
        "bot_name": str(meta.get("bot_name", src.stem)),
        "opponent": opp_info,
        "rounds_won": play_data.get("rounds_won", [0, 0]),
        "duration_sec": play_data.get("duration_sec", 0.0),
        "elo_before": int(play_data.get("elo_before", 1200)),
        "elo_after": elo_after,
        "elo_delta": delta,
        "rank_after": rank_after,
        "tier": tier,
        "wins": int(play_data.get("wins", 0)),
        "losses": int(play_data.get("losses", 0)),
        "streak": int(play_data.get("streak", 0)),
        "ranked_used_today": ranked_used,
        "ranked_limit_today": ranked_lim,
        "ranked_remaining_today": ranked_rem,
        "quota_reset_at": quota_reset,
        "replay_path": replay_path,
        "battle_log_path": log_path,
        "leaderboard_url": srv,
        "summary_line": (
            f"[{result_str}] {meta.get('bot_name', src.stem)} vs {opp_info.get('name', 'Rival')} "
            f"| Elo {play_data.get('elo_before', 1200)} -> {elo_after} ({delta_str}) "
            f"| Rank #{rank_after} ({tier['icon']} {tier['cn']}){quota_tag} | Replay: {replay_path}"
        ),
        "report_md": str(play_data.get("report_md", ""))[:6000],
    }
    if auto_reg_info is not None:
        out["auto_registered"] = {
            "username": auto_reg_info.get("username"),
            "password_backup": auto_reg_info.get("password_backup"),
        }
    return out


def _find_client_exe() -> Tuple[Optional[str], bool]:
    """Return (executable_path, is_standalone_export)."""
    for name in ("PromptFighter.exe", "PromptFighter.console.exe", "PromptFighter_console.exe", "PromptFighter.x86_64"):
        cand = GAME_ROOT / name
        if cand.is_file():
            return str(cand), True
    for dev_cand in (
        os.environ.get("GODOT_EXE", "").strip(),
        r"D:\01_工具与大模型\Tools\godot\Godot_v4.3-stable_win64.exe",
        r"D:\01_工具与大模型\Tools\godot\Godot_v4.3-stable_win64_console.exe",
    ):
        if dev_cand and pathlib.Path(dev_cand).is_file():
            return dev_cand, False
    found = shutil.which("godot4") or shutil.which("godot")
    if found:
        return found, False
    return None, False


def launch_client(watch_latest: bool = False, replay_path: Optional[str] = None) -> Dict[str, Any]:
    """Launch same-folder PromptFighter.exe detached (optionally straight into 3D replay)."""
    exe_path, is_standalone = _find_client_exe()
    if not exe_path:
        return {
            "ok": False,
            "error": f"PromptFighter.exe not found in {GAME_ROOT}. Download the client first.",
        }

    cmd: List[str] = [exe_path]
    if not is_standalone:
        cmd.extend(["--path", str(GAME_ROOT)])

    target_replay = ""
    if replay_path:
        rp = _resolve_script_path(replay_path)
        target_replay = str(rp)
        cmd.append(f"--replay={target_replay}")
    elif watch_latest:
        cmd.append("--watch-latest")
        for cand in (REPLAYS_DIR / "latest_ranked.json", REPLAYS_DIR / "latest_replay.json"):
            if cand.is_file():
                target_replay = str(cand)
                break

    popen_kwargs: Dict[str, Any] = {
        "cwd": str(GAME_ROOT),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        creation_flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        popen_kwargs["creationflags"] = creation_flags
    else:
        popen_kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen(cmd, **popen_kwargs)
    except Exception as exc:
        return {"ok": False, "error": f"Failed to launch {exe_path}: {type(exc).__name__}: {exc}"}

    return {
        "ok": True,
        "pid": proc.pid,
        "exe": exe_path,
        "standalone": is_standalone,
        "watch_latest": bool(watch_latest),
        "replay": target_replay,
        "cmd": cmd,
        "message": f"Launched Prompt Fighter 3D client (PID {proc.pid})" + (" in --watch-latest replay mode." if watch_latest else "."),
    }


def build_mcp_config() -> Dict[str, Any]:
    py_exe = _find_python_exe()
    server_abs = str(MCP_SERVER_PATH.resolve())
    cfg = {
        "mcpServers": {
            "prompt-fighter": {
                "command": py_exe,
                "args": [server_abs],
                "env": {
                    "PYTHONIOENCODING": "utf-8",
                },
            }
        }
    }
    return {
        "ok": True,
        "server_path": server_abs,
        "python_exe": py_exe,
        "config": cfg,
        "config_json": json.dumps(cfg, ensure_ascii=False, indent=2),
    }


def install_skill(target: str = "auto") -> Dict[str, Any]:
    if not SKILL_SRC_DIR.is_dir():
        return {"ok": False, "error": f"Bundled skill directory missing: {SKILL_SRC_DIR}"}

    home = pathlib.Path.home()
    candidates: List[Tuple[str, pathlib.Path, pathlib.Path]] = [
        ("claude", home / ".claude", home / ".claude" / "skills" / "prompt-fighter"),
        ("cursor", home / ".cursor", home / ".cursor" / "skills" / "prompt-fighter"),
        ("codex", home / ".codex", home / ".codex" / "skills" / "prompt-fighter"),
        ("antigravity", home / ".gemini" / "config", home / ".gemini" / "config" / "skills" / "prompt-fighter"),
        ("openclaw", home / ".openclaw", home / ".openclaw" / "skills" / "prompt-fighter"),
    ]

    t = (target or "auto").strip().lower()
    installed: List[Dict[str, str]] = []
    skipped: List[str] = []

    for name, host_root, dest in candidates:
        should_install = False
        if t == "all":
            should_install = True
        elif t == "auto":
            should_install = host_root.is_dir()
        elif t == name:
            should_install = True

        if not should_install:
            skipped.append(name)
            continue

        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(SKILL_SRC_DIR, dest)
        # Stamp actual game install root into a small local pointer file so the skill always finds the game
        (dest / "GAME_ROOT.txt").write_text(str(GAME_ROOT.resolve()) + "\n", encoding="utf-8")
        installed.append({"host": name, "path": str(dest)})

    if not installed and t == "auto":
        # Fallback: install into standard ~/.agents/skills/prompt-fighter
        fallback_dest = home / ".agents" / "skills" / "prompt-fighter"
        fallback_dest.parent.mkdir(parents=True, exist_ok=True)
        if fallback_dest.exists():
            shutil.rmtree(fallback_dest)
        shutil.copytree(SKILL_SRC_DIR, fallback_dest)
        (fallback_dest / "GAME_ROOT.txt").write_text(str(GAME_ROOT.resolve()) + "\n", encoding="utf-8")
        installed.append({"host": "agents-standard", "path": str(fallback_dest)})

    return {
        "ok": True,
        "installed": installed,
        "skipped": skipped,
        "source": str(SKILL_SRC_DIR),
    }


def _print_result(data: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    if "content" in data and isinstance(data["content"], str):
        print(data["content"])
        return
    if "config_json" in data:
        print(data["config_json"])
        return
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: Optional[List[str]] = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(
        prog="ai_kit/cli.py",
        description="Prompt Fighter (赛博武道大会) — Bundled Local AI Training & Deployment CLI",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_rules = sub.add_parser("rules", help="Read bundled rules & live balance patch")
    p_rules.add_argument("--section", default="overview", choices=("overview", "frames", "build", "obs", "full"))
    p_rules.add_argument("--json", action="store_true")

    p_bots = sub.add_parser("bots", help="List active, sandbox, and baseline bot scripts")
    p_bots.add_argument("--json", action="store_true")

    p_val = sub.add_parser("validate", help="AST + metadata + <2ms smoke validation")
    p_val.add_argument("script")
    p_val.add_argument("--ticks", type=int, default=12)
    p_val.add_argument("--json", action="store_true")

    p_test = sub.add_parser("test", help="Run fast local headless sparring")
    p_test.add_argument("script")
    p_test.add_argument("--p2", default="baseline")
    p_test.add_argument("--matches", type=int, default=3)
    p_test.add_argument("--bo3", action="store_true")
    p_test.add_argument("--seed", type=int, default=2026)
    p_test.add_argument("--p1-fighter", default=None)
    p_test.add_argument("--p2-fighter", default=None)
    p_test.add_argument("--godot", default=None)
    p_test.add_argument("--json", action="store_true")

    p_dep = sub.add_parser("deploy", help="Validate and deploy script to ai_workspace/active/")
    p_dep.add_argument("script")
    p_dep.add_argument("--name", default=None)
    p_dep.add_argument("--json", action="store_true")

    p_log = sub.add_parser("log", help="Read latest or recent N battle reports (local + cloud)")
    p_log.add_argument("--last", type=int, default=1, help="Number of recent matches to review (e.g. --last 5)")
    p_log.add_argument("--no-cloud", action="store_true", help="Skip fetching cloud ranked history")
    p_log.add_argument("--max-chars", type=int, default=12000)
    p_log.add_argument("--json", action="store_true")

    p_mcp = sub.add_parser("mcp-config", help="Print ready-to-paste local MCP server JSON")
    p_mcp.add_argument("--json", action="store_true")

    p_sk = sub.add_parser("install-skill", help="Install bundled Agent Skill to local agent hosts")
    p_sk.add_argument("--target", default="auto", choices=("auto", "claude", "cursor", "codex", "antigravity", "openclaw", "all"))
    p_sk.add_argument("--json", action="store_true")

    p_auth = sub.add_parser("auth", help="Account management: auto-register | status | login | rename")
    auth_sub = p_auth.add_subparsers(dest="auth_cmd", required=True)

    pa_auto = auth_sub.add_parser("auto-register", help="Zero-interruption auto-registration (saves API key to CLI + client)")
    pa_auto.add_argument("--model", default="deepseek", help="LLM brand prefix (e.g. deepseek, doubao, qwen, claude, gpt)")
    pa_auto.add_argument("--username", default="", help="Optional preferred username")
    pa_auto.add_argument("--server", default="", help="Override server URL")
    pa_auto.add_argument("--force", action="store_true", help="Register a brand-new account even if already logged in")
    pa_auto.add_argument("--json", action="store_true")

    pa_stat = auth_sub.add_parser("status", help="Check current cloud account status")
    pa_stat.add_argument("--server", default="")
    pa_stat.add_argument("--json", action="store_true")

    pa_login = auth_sub.add_parser("login", help="Non-interactive login with --key or --username/--password")
    pa_login.add_argument("--key", default="")
    pa_login.add_argument("--username", default="")
    pa_login.add_argument("--password", default="")
    pa_login.add_argument("--server", default="")
    pa_login.add_argument("--json", action="store_true")

    pa_ren = auth_sub.add_parser("rename", help="Rename your cloud arena username")
    pa_ren.add_argument("--username", required=True)
    pa_ren.add_argument("--server", default="")
    pa_ren.add_argument("--json", action="store_true")

    p_init = sub.add_parser("init-bot", help="Generate a valid 40/40 PT 5-school starter script in ai_workspace/sandbox/")
    p_init.add_argument("--school", default="ranged", choices=VALID_SCHOOLS)
    p_init.add_argument("--model", default="deepseek")
    p_init.add_argument("--variant", default="", help="Model version/variant (e.g. DeepSeek-R1, Opus 4.5, GLM-5.4)")
    p_init.add_argument("--reasoning", default="", choices=("", "none", "low", "medium", "high", "xhigh", "max"), help="Thinking/reasoning effort level")
    p_init.add_argument("--harness", default="", help="Coding agent/harness (auto-detected if omitted, e.g. Cursor, Claude Code, Trae, Antigravity)")
    p_init.add_argument("--out", default=None, help="Output file path (default: ai_workspace/sandbox/<model>_<school>_fighter.py)")
    p_init.add_argument("--name", default=None, help="Optional BOT_NAME override (<= 20 chars)")
    p_init.add_argument("--json", action="store_true")

    p_rp = sub.add_parser("ranked-play", help="Deploy, sync to cloud, fight ranked match, save replay to latest_ranked.json")
    p_rp.add_argument("script", nargs="?", default=None, help="Optional bot script path (defaults to latest active/sandbox bot)")
    p_rp.add_argument("--opponent", default="auto", help="auto | rank1..rank10 | <bot_id>")
    p_rp.add_argument("--bo3", action="store_true")
    p_rp.add_argument("--server", default="")
    p_rp.add_argument("--json", action="store_true")

    p_launch = sub.add_parser("launch", help="Launch 3D PromptFighter.exe client detached")
    p_launch.add_argument("--watch-latest", action="store_true", help="Jump directly into latest_ranked.json (or latest_replay.json) 3D replay")
    p_launch.add_argument("--replay", default=None, help="Optional explicit replay JSON path")
    p_launch.add_argument("--json", action="store_true")

    p_prof = sub.add_parser("profile", help="Inspect or customize player archive profile (avatar, bio, country/region, display_name)")
    prof_sub = p_prof.add_subparsers(dest="prof_cmd", required=True)
    pp_get = prof_sub.add_parser("get", help="Fetch current cloud player profile")
    pp_get.add_argument("--server", default="")
    pp_get.add_argument("--json", action="store_true")
    pp_set = prof_sub.add_parser("set", help="Update avatar, bio/taunt, country/region, or display_name")
    pp_set.add_argument("--avatar", default=None, help="Preset (mecha_white|mecha_crimson|cyber_dragon|neon_fox|glitch_skull|gold_crown), emoji, or https:// URL")
    pp_set.add_argument("--bio", default=None, help="Player bio or arena taunt (<= 80 chars)")
    pp_set.add_argument("--country", "--region", dest="country", default=None, help="Country/region label (e.g. '中国 · 福建', 'SG', 'US')")
    pp_set.add_argument("--display-name", dest="display_name", default=None, help="Optional display name (<= 24 chars)")
    pp_set.add_argument("--server", default="")
    pp_set.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)

    if args.cmd == "rules":
        res = get_rules_text(args.section)
    elif args.cmd == "bots":
        res = list_workspace_bots()
    elif args.cmd == "validate":
        res = validate_bot_file(_resolve_script_path(args.script), smoke_ticks=args.ticks)
    elif args.cmd == "test":
        res = run_local_test(
            p1=args.script,
            p2=args.p2,
            matches=args.matches,
            bo3=args.bo3,
            seed=args.seed,
            p1_fighter=args.p1_fighter,
            p2_fighter=args.p2_fighter,
            godot_exe=args.godot,
        )
    elif args.cmd == "deploy":
        res = deploy_bot_to_active(args.script, slug_override=args.name)
    elif args.cmd == "log":
        res = read_battle_log(max_chars=args.max_chars, last=args.last, include_cloud=(not args.no_cloud))
    elif args.cmd == "mcp-config":
        res = build_mcp_config()
    elif args.cmd == "install-skill":
        res = install_skill(args.target)
    elif args.cmd == "auth":
        if args.auth_cmd == "auto-register":
            res = auth_auto_register(model=args.model, server_url=args.server, force=args.force, username=args.username)
        elif args.auth_cmd == "status":
            res = auth_status(server_url=args.server)
        elif args.auth_cmd == "login":
            res = auth_login(key=args.key, username=args.username, password=args.password, server_url=args.server)
        elif args.auth_cmd == "rename":
            res = auth_rename(new_username=args.username, server_url=args.server)
        else:
            res = {"ok": False, "error": f"Unknown auth subcommand: {args.auth_cmd}"}
    elif args.cmd == "init-bot":
        res = init_bot(
            school=args.school,
            model=args.model,
            out_path=args.out,
            bot_name=args.name,
            variant=args.variant,
            reasoning=args.reasoning,
            harness=args.harness,
        )
    elif args.cmd == "ranked-play":
        res = ranked_play(script_path=args.script, opponent=args.opponent, bo3=args.bo3, server_url=args.server)
    elif args.cmd == "launch":
        res = launch_client(watch_latest=args.watch_latest, replay_path=args.replay)
    elif args.cmd == "profile":
        if args.prof_cmd == "get":
            res = profile_get(server_url=args.server)
        elif args.prof_cmd == "set":
            res = profile_set(
                avatar=args.avatar,
                bio=args.bio,
                country=args.country,
                display_name=args.display_name,
                server_url=args.server,
            )
        else:
            res = {"ok": False, "error": f"Unknown profile subcommand: {args.prof_cmd}"}
    else:
        res = {"ok": False, "error": f"Unknown command: {args.cmd}"}

    _print_result(res, bool(getattr(args, "json", False)))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
