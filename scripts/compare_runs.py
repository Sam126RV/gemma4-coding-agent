"""Compares eval runs (runs/<timestamp>/results): score, speed, thinking length and edit timing.
    python3 -I scripts/compare_runs.py NAME=runs/20261015-233143 NAME2=runs/20261018-191600 ...
"""
import json
import statistics
import sys
from pathlib import Path


def run_stats(run: Path) -> dict:
    summary = json.loads((run / 'results' / 'my_summary.json').read_text())
    tasks = {t['id']: t for t in summary['tasks']}
    comp_per_step, first_edits, late, budget_refused, get_status = [], [], 0, 0, 0
    for tid in tasks:
        trace = json.loads((run / 'results' / 'traces' / f'trace_{tid}.json').read_text())
        n, first_edit = 0, None
        for step in trace['steps']:
            tokens = (step.get('metrics') or {}).get('completion_tokens')
            if tokens:
                comp_per_step.append(tokens)
            for call in step.get('tool_calls') or []:
                n += 1
                name = call['function_name']
                observation = str((step.get('observation') or {}).get('content', ''))
                if name == 'get_status':
                    get_status += 1
                if name in ('edit_file', 'write_file') and 'BudgetExceeded' in observation:
                    budget_refused += 1
                if first_edit is None and name in ('edit_file', 'write_file') and 'BudgetExceeded' not in observation:
                    first_edit = n
        first_edits.append(first_edit)
        late += first_edit is None or first_edit > 12
    durations = [t['duration_s'] for t in tasks.values()]
    return {
        'tasks': len(tasks),
        'solved': sum(t['resolved'] for t in tasks.values()),
        'empty_patches': sum(t['patch_chars'] == 0 for t in tasks.values()),
        'mean_min': round(statistics.mean(durations) / 60, 2),
        'p90_min': round(sorted(durations)[int(0.9 * len(durations)) - 1] / 60, 2),
        'tok_per_step': round(statistics.mean(comp_per_step)),
        'mean_first_edit': round(statistics.mean(e for e in first_edits if e), 1),
        'edit_after_12_or_never': late,
        'edits_refused_by_budget': budget_refused,
        'get_status_calls': get_status,
        '_resolved': {tid for tid, t in tasks.items() if t['resolved']},
    }


def main() -> None:
    runs = [arg.split('=', 1) for arg in sys.argv[1:]]
    stats = {name: run_stats(Path(path)) for name, path in runs}
    keys = [k for k in next(iter(stats.values())) if not k.startswith('_')]
    print(f"{'':24}" + ''.join(f'{name:>12}' for name in stats))
    for k in keys:
        print(f'{k:24}' + ''.join(f'{s[k]!s:>12}' for s in stats.values()))
    names = list(stats)
    for other in names[1:]:
        a, b = stats[names[0]]['_resolved'], stats[other]['_resolved']
        print(f'{other} vs {names[0]}: +{sorted(b - a)} -{sorted(a - b)}')


if __name__ == '__main__':
    main()
