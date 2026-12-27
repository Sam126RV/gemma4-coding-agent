#!/usr/bin/env python3
"""Checks an agent folder against the competition's submission rules.

Usage: python scripts/check_submission.py [agent_dir] [--hidden-tasks N]
Exits non-zero if any rule is broken; warnings don't fail the check.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

# Allowed per the 2026-10-12 moderator announcement and the updated official starter notebook.
# The Overview still lists only the 31B, so anything else gets a warning until a submission with it scores.
ALLOWED_MODELS = {'gemma-4-31b-it-qat-w4a16-ct', 'gemma-4-12b-it-qat-w4a16-ct',
                  'gemma-4-e4b-it-qat-w4a16-ct', 'gemma-4-e2b-it-qat-w4a16-ct'}
OVERVIEW_MODEL = 'gemma-4-31b-it-qat-w4a16-ct'
ROOT_CONFIGS = ('agent.yaml', 'agent.yml', 'root_agent.yaml', 'root_agent.yml')
ALLOWED_EXTENSIONS = {'.yaml', '.yml', '.md', '.txt', '.py', '.json', '.safetensors'}
MAX_TOTAL_BYTES = 3 * 1024**3
HARNESS_TOOLS = {
    'run_command', 'submit_patch', 'get_status', 'read_file', 'edit_file', 'write_file',
    'get_code_neighbors', 'search_similar_code', 'get_code_subgraph',
}
FORBIDDEN_GEN_FIELDS = {'tools', 'system_instruction', 'http_options', 'safety_settings', 'response_schema'}
CONTEXT_TOKENS = 32768
# verification_timeout_seconds (Phase 2 pytest) is read by the official starter notebook
EVAL_KEYS = {'timeout_seconds', 'max_tool_calls', 'max_time_minutes', 'max_turns', 'verification_timeout_seconds'}
STATE_VARS = {'problem_description', 'hints'}  # ADK fills {name} in instructions from session state
TIME_LIMIT_MINUTES = 12 * 60
NOT_IN_SUBMISSION = {'dataset-metadata.json'}  # Kaggle dataset metadata, excluded when packaging

errors: list[str] = []
warnings: list[str] = []


class Include:
    def __init__(self, path: str):
        self.path = path


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor('!include', lambda loader, node: Include(loader.construct_scalar(node)))


def load(path: Path, root: Path, seen: set[Path]) -> object:
    """Loads YAML, resolving !include relative to the including file, like the harness."""
    def resolve(value, base: Path):
        if isinstance(value, Include):
            rel = value.path
            if rel.startswith('/') or '\0' in rel:
                errors.append(f'{path.relative_to(root)}: !include {rel!r} leaves the submission root')
                return None
            target = base / rel
            if target.is_symlink() or not target.resolve().is_relative_to(root.resolve()):
                errors.append(f'{path.relative_to(root)}: !include {rel!r} leaves the submission root')
                return None
            if not target.is_file():
                errors.append(f'{path.relative_to(root)}: !include {rel!r} does not exist')
                return None
            if target.suffix in ('.md', '.txt'):
                return target.read_text(encoding='utf-8')
            if target.resolve() in seen:
                errors.append(f'!include cycle at {target.relative_to(root)}')
                return None
            return load(target, root, seen | {target.resolve()})
        if isinstance(value, dict):
            return {k: resolve(v, base) for k, v in value.items()}
        if isinstance(value, list):
            return [resolve(v, base) for v in value]
        return value

    return resolve(yaml.load(path.read_text(encoding='utf-8'), Loader=Loader), path.parent)


def check_agent(cfg: dict, where: str, root: Path, base: Path, models: set[str], visited: set[Path]) -> None:
    kind = cfg.get('agent_class', 'LlmAgent')
    if not cfg.get('name'):
        errors.append(f'{where}: agent has no name')
    if kind == 'LlmAgent':
        model = str(cfg.get('model', '')).strip()
        model = re.sub(r'^(openai|google|hosted_vllm|custom)/', '', model)
        models.add(model)
        if cfg.get('adapter'):
            ad = root / 'adapters' / cfg['adapter']
            if not (ad / 'adapter_config.json').is_file() or not (ad / 'adapter_model.safetensors').is_file():
                errors.append(f'{where}: adapter {cfg["adapter"]!r} is missing adapter_config.json or adapter_model.safetensors')
        instr = cfg.get('instruction') or ''
        for var in sorted(set(re.findall(r'(?<!\{)\{([A-Za-z_][A-Za-z0-9_]*)\??\}(?!\})', instr)) - STATE_VARS):
            errors.append(f'{where}: instruction has placeholder {{{var}}}, which is not in session state (ADK would fail)')
        gen = cfg.get('generate_content_config') or {}
        for f in sorted(FORBIDDEN_GEN_FIELDS & set(gen)):
            errors.append(f'{where}: generate_content_config.{f} is not allowed')
        out = gen.get('max_output_tokens', 16384)
        think = (gen.get('thinking_config') or {}).get('thinking_budget', 4096)
        if not 1 <= out <= CONTEXT_TOKENS:
            errors.append(f'{where}: max_output_tokens={out} outside 1..{CONTEXT_TOKENS}')
        if not 0 <= think <= CONTEXT_TOKENS:
            errors.append(f'{where}: thinking_budget={think} outside 0..{CONTEXT_TOKENS}')
        if out > CONTEXT_TOKENS // 2:
            warnings.append(f'{where}: max_output_tokens={out} leaves under 16k tokens of context '
                            '(caused ContextWindowExceededError in run v5)')
        for tool in cfg.get('tools') or []:
            if isinstance(tool, str):
                if tool not in HARNESS_TOOLS:
                    errors.append(f'{where}: tool {tool!r} is not a harness tool')
            elif isinstance(tool, dict) and 'agent_tool' in tool:
                follow(tool['agent_tool'].get('config_path'), where, root, base, models, visited)
            elif isinstance(tool, dict):
                check_agent(tool, f'{where} > inline tool', root, base, models, visited)
            else:
                errors.append(f'{where}: unrecognised tool entry {tool!r}')
    elif kind == 'LoopAgent':
        n = cfg.get('max_iterations', 500)
        if not 1 <= n <= 500:
            errors.append(f'{where}: max_iterations={n} outside 1..500')
    for sub in cfg.get('sub_agents') or []:
        if isinstance(sub, dict) and 'config_path' in sub:
            follow(sub['config_path'], where, root, base, models, visited)
        elif isinstance(sub, dict):
            check_agent(sub, f'{where} > inline sub-agent', root, base, models, visited)


def follow(rel, where: str, root: Path, base: Path, models: set[str], visited: set[Path]) -> None:
    if not rel or rel.startswith('/') or not (base / rel).resolve().is_relative_to(root.resolve()):
        errors.append(f'{where}: config_path {rel!r} is missing or leaves the submission root')
        return
    target = base / rel
    if not target.is_file():
        errors.append(f'{where}: config_path {rel!r} does not exist')
        return
    if target.resolve() in visited:
        return
    visited.add(target.resolve())
    cfg = load(target, root, {target.resolve()})
    if isinstance(cfg, dict):
        check_agent(cfg, str(target.relative_to(root)), root, target.parent, models, visited)


def check_submission(sub: Path, hidden_tasks: int | None) -> None:
    files = [p for p in sub.rglob('*') if p.name not in NOT_IN_SUBMISSION and '__pycache__' not in p.parts]
    roots = [n for n in ROOT_CONFIGS if (sub / n).is_file()]
    if len(roots) != 1:
        errors.append(f'need exactly one root config ({", ".join(ROOT_CONFIGS)}), found {roots or "none"}')
    total = 0
    for p in files:
        rel = p.relative_to(sub)
        if p.is_symlink():
            errors.append(f'{rel}: symlinks are not allowed')
            continue
        if p.is_file():
            total += p.stat().st_size
            if p.suffix.lower() not in ALLOWED_EXTENSIONS:
                errors.append(f'{rel}: extension {p.suffix or "(none)"} is not allowed')
    if total >= MAX_TOTAL_BYTES:
        errors.append(f'total size {total:,} bytes is over 3 GiB')
    for skill_md in sub.glob('skills/*/SKILL.md'):
        if not re.search(r'^name:\s*\S', skill_md.read_text(encoding='utf-8').split('---')[1] if
                         skill_md.read_text(encoding='utf-8').startswith('---') else '', re.M):
            errors.append(f'{skill_md.relative_to(sub)}: needs YAML frontmatter with name:')
    for d in sub.glob('skills/*'):
        if d.is_dir() and not (d / 'SKILL.md').is_file():
            errors.append(f'{d.relative_to(sub)}: skill directory without SKILL.md')

    if roots:
        models: set[str] = set()
        root_path = sub / roots[0]
        cfg = load(root_path, sub, {root_path.resolve()})
        if not isinstance(cfg, dict):
            errors.append(f'{roots[0]}: not a mapping')
        else:
            check_agent(cfg, roots[0], sub, sub, models, {root_path.resolve()})
        if len(models) != 1:
            errors.append(f'all agents must declare the same single base model, found {sorted(models)}')
        elif not models <= ALLOWED_MODELS:
            errors.append(f'model {next(iter(models))!r} is not allowed (allowed: {sorted(ALLOWED_MODELS)})')
        elif models != {OVERVIEW_MODEL}:
            warnings.append(f'model {next(iter(models))!r} is allowed by the moderators but the Overview still lists '
                            f'only {OVERVIEW_MODEL}; confirm with a scored submission')

    ev_path = sub / 'eval_config.yaml'
    if not ev_path.is_file():
        warnings.append('no eval_config.yaml: harness defaults (60 min / 100 calls per task) would blow the 12-hour limit')
        return
    raw = yaml.safe_load(ev_path.read_text(encoding='utf-8')) or {}
    ev = raw.get('evaluation', raw)
    for k in sorted(set(ev) - EVAL_KEYS):
        warnings.append(f'eval_config.yaml: unknown key {k!r} (ignored by the harness)')
    minutes = float(ev.get('max_time_minutes', 60))
    print(f'Per-task budget: {minutes:g} min, {ev.get("max_tool_calls", 100)} tool calls, '
          f'{ev.get("timeout_seconds", 300)} s per command, {ev.get("max_turns", 500)} turns')
    print(f'Worst case fits {int(TIME_LIMIT_MINUTES // minutes)} tasks in the 12-hour limit (setup time not included)')
    if hidden_tasks:
        worst = hidden_tasks * minutes
        if worst > TIME_LIMIT_MINUTES:
            warnings.append(f'{hidden_tasks} tasks × {minutes:g} min = {worst / 60:.1f} h worst case, over the 12-hour limit')


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('submission', nargs='?', default=str(ROOT / 'agent'))
    ap.add_argument('--hidden-tasks', type=int, default=None, help='assumed hidden-set size for the 12-hour check')
    args = ap.parse_args()
    sub = Path(args.submission)
    check_submission(sub, args.hidden_tasks)
    for w in warnings:
        print(f'WARNING: {w}')
    for e in errors:
        print(f'ERROR: {e}')
    print('OK: follows the rules' if not errors else f'FAILED: {len(errors)} rule violation(s)')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
