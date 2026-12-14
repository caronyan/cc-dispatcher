"""Installed dispatch agents and their account's models, discovered through read-only commands."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hd_config import EFFORTS

AGENT_LABELS = {"codex": "Codex", "claude": "Claude Code", "agy": "Antigravity CLI"}
SOURCE_NAMES = {"Routing groups": "路由组"}
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
AGY_MODEL = re.compile(r"^(.+)-(" + "|".join(EFFORTS) + r")$")


def run_magpie(args: list[str]) -> str | None:
    """Only the discovery commands may reach magpie; an unavailable command returns None."""
    if not (args in (["ls"], ["status", "--json"], ["providers"])
            or len(args) == 2 and args[0] == "models" and args[1] in AGENT_LABELS):
        raise ValueError(f"magpie command is not read-only: {args!r}")
    try:
        result = subprocess.run(["magpie", *args], capture_output=True, text=True,
                                timeout=20, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return None
    return ANSI.sub("", result.stdout) if result.returncode == 0 else None


def _codex_config() -> Path:
    """The config the `codex` command reads: $CODEX_HOME, else the one a wrapper script on PATH exports, else ~/.codex."""
    home = os.environ.get("CODEX_HOME")
    command = None if home else shutil.which("codex")
    if command:
        try:
            head = Path(command).read_bytes()[:65536]
            script = head.decode("utf-8") if head.startswith(b"#!") else ""
        except (OSError, UnicodeError):
            script = ""
        match = re.search(r"""^\s*(?:export\s+)?CODEX_HOME=["']?([^"'\s;]+)""", script, re.M)
        home = match and os.path.expanduser(match.group(1).replace("${HOME}", "~").replace("$HOME", "~"))
    return Path(home or Path.home() / ".codex") / "config.toml"


def _magpie_url() -> str | None:
    status = json.loads(run_magpie(["status", "--json"]) or "null")
    url = status.get("url") if isinstance(status, dict) else None
    return url.rstrip("/") if isinstance(url, str) and url else None


def _codex_via() -> str:
    """magpie when Codex's top-level provider is magpie's, or any provider whose base_url is magpie's gateway."""
    try:
        text = _codex_config().read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return "own"
    value = r"""\s*=\s*(?:"([^"]*)"|'([^']*)')\s*(?:#.*)?"""
    provider, section, base = None, None, None
    for line in text.splitlines():
        header = re.fullmatch(r"\s*\[([^\[\]]+)\]\s*(?:#.*)?", line)
        if header:
            section = header.group(1).strip()
            continue
        found = re.fullmatch(r"""\s*(?:model_provider|"model_provider"|'model_provider')""" + value, line)
        if found and section is None:
            provider = found.group(1) if found.group(1) is not None else found.group(2)
        found = re.fullmatch(r"""\s*(?:base_url|"base_url"|'base_url')""" + value, line)
        if found and provider and section == f"model_providers.{provider}":
            base = found.group(1) if found.group(1) is not None else found.group(2)
    if provider == "magpie":
        return "magpie"
    if not provider or not base:
        return "own"
    try:
        url = _magpie_url()
    except ValueError:
        return "own"
    return "magpie" if url and re.sub(r"/v1$", "", base.rstrip("/")) == url else "own"


def _claude_via() -> str:
    directory = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        settings = json.loads((directory / "settings.json").read_text(encoding="utf-8"))
        env = settings.get("env") if isinstance(settings, dict) else None
        base = env.get("ANTHROPIC_BASE_URL") if isinstance(env, dict) else None
        if not isinstance(base, str) or not base.rstrip("/"):
            return "own"
        return "magpie" if base.rstrip("/") == _magpie_url() else "own"
    except (OSError, ValueError, UnicodeError):
        return "own"


def _magpie_groups(agent: str, via: str) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    group: dict[str, Any] | None = None
    for line in (run_magpie(["models", agent]) or "").splitlines():
        if not line.startswith("  ") or line.startswith("   "):
            continue
        text = line[2:].strip()
        columns = re.split(r"\s{2,}|\t", text)
        if re.fullmatch(r"[\w.-]+/[^\s]+", columns[0]):
            if group is None or len(columns) != 3:
                continue
            model, label, levels = columns
            provider, _, bare = model.partition("/")
            efforts = [effort for effort in EFFORTS if effort in levels.split("/")]
            if efforts and (via == "magpie" or provider == agent):
                group["models"].append({"id": model if via == "magpie" else bare,
                                        "label": label, "efforts": efforts})
        elif (len(columns) == 1 and re.fullmatch(r"[^\W\d_][\w .()+-]*", text)
              and not re.search(r"\bis shown\b|\bmore models\b", text)):
            group = {"source": SOURCE_NAMES.get(text, text), "models": []}
            groups.append(group)
    return [group for group in groups if group["models"]]


def _agy_groups(agy_models: Callable[[], list[str] | None]) -> list[dict[str, Any]]:
    families: dict[str, dict[str, Any]] = {}
    for row in agy_models() or []:
        model, _, label = row.partition("\t")
        match = AGY_MODEL.fullmatch(model.strip())
        if not match:
            continue
        family, effort = match.groups()
        if family not in families:
            label = re.sub(r" \((?:" + "|".join(EFFORTS) + r")\)$", "", label.strip(), flags=re.I)
            families[family] = {"id": family, "label": label or family, "efforts": []}
        families[family]["efforts"].append(effort)
    for item in families.values():
        item["efforts"] = [effort for effort in EFFORTS if effort in item["efforts"]]
    return [{"source": AGENT_LABELS["agy"], "models": list(families.values())}] if families else []


def choices(agy_models: Callable[[], list[str] | None]) -> dict:
    """The installed agents, with models available through their current account or gateway."""
    if not shutil.which("magpie"):
        return {"magpie": False}
    installed = run_magpie(["ls"])
    if installed is None:
        return {"magpie": False}
    agents = {}
    for agent, label in AGENT_LABELS.items():
        if not re.search(r"^  " + re.escape(label) + r"(?:\s{2,}|$)", installed, re.M):
            continue
        via = _codex_via() if agent == "codex" else _claude_via() if agent == "claude" else "own"
        groups = _agy_groups(agy_models) if agent == "agy" else _magpie_groups(agent, via)
        agents[agent] = {"label": label, "via": via, "groups": groups}
    return {"magpie": True, "agents": agents}
