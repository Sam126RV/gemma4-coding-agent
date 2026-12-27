"""Checks the current changes: compiles them, flags mistakes, and runs the most related tests.

run_skill_script(skill_name="swe", file_path="scripts/check.py", args={})
run_skill_script(skill_name="swe", file_path="scripts/check.py", args={"test": "tests/test_x.py", "k": "name"})

Prints one verdict line first (CHECK OK / CHECK FAIL / CHECK WARN), then details: changed files,
compile errors, edited test files, stray scratch files, and the tail of a targeted pytest run.
Without "test", it picks up to two test files whose names match the changed modules.
"""
import argparse
import os
import py_compile
import re
import subprocess



def find_workspace() -> str:
    """The repo root. The subprocess sandbox only rewrites '/workspace' inside commands, not inside this file,
    and the skill wrapper chdirs to a temp dir; bash's PWD and PYTHONPATH still point at the real workspace."""
    candidates = [os.environ.get('SWE_WORKSPACE'), '/workspace', os.environ.get('PWD'),
                  *os.environ.get('PYTHONPATH', '').split(os.pathsep)]
    for c in candidates:
        if c and os.path.isdir(os.path.join(c, '.git')):
            return c
    return '/workspace'


WS = find_workspace()
TEST_TIMEOUT = 150


def git(*args: str) -> str:
    return subprocess.run(['git', '-C', WS, *args], capture_output=True, text=True).stdout


def is_test(path: str) -> bool:
    name = os.path.basename(path)
    return path.startswith(('tests/', 'test/')) or '/tests/' in path or name.startswith('test_') or name.endswith('_test.py')


def changed_symbols(sources: list[str]) -> list[str]:
    """Function/class names around the changed lines (hunk headers and changed def/class lines)."""
    diff = git('diff', '-U0', '--', *sources) if sources else ''
    names = re.findall(r'^@@[^@]*@@\s*(?:async\s+)?(?:def|class)\s+(\w+)', diff, re.M)
    names += re.findall(r'^[+-]\s*(?:async\s+)?(?:def|class)\s+(\w+)', diff, re.M)
    return [n for n in dict.fromkeys(names) if not n.startswith('__')]


def related_tests(sources: list[str]) -> list[str]:
    tests = [t for t in git('ls-files', '*.py').split() if is_test(t) and os.path.basename(t).startswith('test')]
    picks = []
    for src in sources:
        stem = os.path.basename(src)[:-3]
        if stem == '__init__':
            stem = os.path.basename(os.path.dirname(src))
        exact = [t for t in tests if os.path.basename(t) in (f'test_{stem}.py', f'{stem}_test.py')]
        loose = [t for t in tests if stem in os.path.basename(t) and t not in exact]
        for t in sorted(exact) + sorted(loose, key=len):
            if t not in picks:
                picks.append(t)
                break
    if not picks:  # tests named after features (fastapi): rank test files by how many changed names they use
        hits: dict[str, int] = {}
        for name in changed_symbols(sources)[:6]:
            for t in git('grep', '-l', '-w', '-F', '-e', name, '--', *tests).split() if tests else []:
                hits[t] = hits.get(t, 0) + 1
        picks = sorted(hits, key=lambda t: (-hits[t], len(t)))[:2]
    return picks[:2]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--test', default='')
    ap.add_argument('--k', default='')
    a = ap.parse_args()

    status = git('status', '--porcelain', '--untracked-files=all').splitlines()
    changed, untracked = [], []
    for line in status:
        code, path = line[:2], line[3:].strip().strip('"')
        if ' -> ' in path:
            path = path.split(' -> ', 1)[1]
        (untracked if code == '??' else changed).append(path)
    problems, warnings, details = [], [], []

    if not changed and not untracked:
        print('CHECK FAIL: no changes yet. Edit a source file first (edit.py or edit_file).')
        return
    details.append('Changed: ' + ', '.join(changed + [f'{u} (new)' for u in untracked]))

    tests_edited = [p for p in changed + untracked if is_test(p)]
    if tests_edited:
        problems.append('test files edited: ' + ', '.join(tests_edited)
                        + ' -> undo with `git checkout -- <file>` (or delete if new); fix the source instead')
    scratch = [u for u in untracked if not is_test(u) and re.search(r'(repro|scratch|debug|tmp|temp|try)', u, re.I)]
    if scratch:
        warnings.append('scratch files will be in the patch: ' + ', '.join(scratch) + ' -> delete them')

    for p in changed + untracked:
        if p.endswith('.py') and os.path.isfile(os.path.join(WS, p)):
            try:
                py_compile.compile(os.path.join(WS, p), doraise=True)
            except py_compile.PyCompileError as e:
                problems.append(f'{p} does not compile: {str(e.msg).strip().splitlines()[-1]}')

    sources = [p for p in changed + untracked if p.endswith('.py') and not is_test(p) and p not in scratch]
    targets = [a.test] if a.test else related_tests(sources)
    test_summary = ''
    if targets and not any('does not compile' in p for p in problems):
        cmd = ['python', '-m', 'pytest', '-x', '-q', '--no-header', '-p', 'no:cacheprovider', *targets]
        if a.k:
            cmd += ['-k', a.k]
        try:
            r = subprocess.run(cmd, cwd=WS, capture_output=True, text=True, timeout=TEST_TIMEOUT)
            out = (r.stdout + r.stderr).strip().splitlines()
            test_summary = out[-1] if out else ''
            details.append(f'$ {" ".join(cmd[2:])}\n' + '\n'.join(out[-25:]))
            if r.returncode == 5:
                warnings.append(f'no tests collected from {targets}' + (f' with -k {a.k}' if a.k else ''))
            elif r.returncode != 0:
                problems.append(f'tests failed: {test_summary}. If the failure is unrelated to your change '
                                '(missing fixture, import error elsewhere), ignore it')
        except subprocess.TimeoutExpired:
            warnings.append(f'tests timed out after {TEST_TIMEOUT}s; pass a narrower "test" or "k"')
    elif not targets:
        warnings.append('no related test file found; pass {"test": "tests/<file>.py"} to run one')

    if problems:
        print('CHECK FAIL: ' + ' | '.join(problems))
    elif warnings:
        print('CHECK WARN: ' + ' | '.join(warnings))
    else:
        print('CHECK OK: changes compile' + (f'; tests: {test_summary}' if test_summary else '') + '. Next: submit_patch.')
    if problems and warnings:
        print('Also: ' + ' | '.join(warnings))
    print('\n'.join(details))


if __name__ == '__main__':
    main()
