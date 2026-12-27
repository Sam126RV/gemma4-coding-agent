"""Ranks the files most likely to need the fix, from identifiers in the issue text.

run_skill_script(skill_name="swe", file_path="scripts/locate.py",
                 args={"query": "<names, error messages or a short excerpt of the issue>"})

Pulls identifiers (snake_case, CamelCase, dotted names, `backticked` words, quoted messages) out of the
query, git-greps each in /workspace, and scores files by how many distinct identifiers they contain,
weighting rare identifiers more. Definitions (def/class lines) are listed first.
"""
import argparse
import math
import os
import re
import subprocess
from collections import defaultdict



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
MAX_TERMS = 25
TOP_FILES = 6
LINES_PER_FILE = 4
STOP = set('''
self none true false return import from class def with assert raise async await lambda yield pass break
continue elif else while for try except finally global nonlocal print object type list dict str int float
bool bytes tuple set value values data name names error errors issue example code file files test tests
python should would could when this that there their which where what using used returns argument
arguments function functions method methods parameter parameters default option options expected actual
behavior behaviour result results output input version current problem description following called
fix fixes fixed issue issues https http github textualize fastapi rich pull request changes change updated update
updates latest feature features support documentation docstrings docstring checklist comment comments appropriate
other black args kwargs thanks please also like just make makes made need needs work works working seems
added adds adding new old instead because however currently already still able want wants without
'''.split())


def git(*args: str) -> str:
    return subprocess.run(['git', '-C', WS, *args], capture_output=True, text=True).stdout


JUNK = re.compile(r'(https?:|www\.|github|\.(md|rst|txt|com|org|io|net|html|yml|yaml|toml|cfg)$)', re.I)
WEIGHT = {'phrase': 2.0, 'ident': 1.0, 'word': 0.4}
MAX_WORDS = 12


def terms_from(query: str) -> list[tuple[str, str]]:
    """(term, kind) pairs; kind is 'phrase' (quoted text), 'ident' (code-like name) or 'word' (plain word)."""
    found: dict[str, str] = {}
    for phrase in re.findall(r'"([^"\n]{8,80})"', query):  # not backticks: `a` text `b` would pair across spans
        phrase = phrase.strip()
        if ' ' in phrase and not JUNK.search(phrase):
            found.setdefault(phrase, 'phrase')
    backticked = set()
    for chunk in re.findall(r'`([^`\n]{2,80})`', query):
        backticked.update(re.findall(r'[A-Za-z_][A-Za-z0-9_]*', chunk))
    words: dict[str, int] = {}
    for tok in re.findall(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*', query):
        if JUNK.search(tok):
            continue
        parts = tok.split('.')
        for p in ([tok] if len(parts) > 1 else []) + parts:
            low = p.lower()
            if low in STOP or len(p) < 3:
                continue
            if ('_' in p.strip('_') or re.search(r'[a-z][A-Z]', p) or '.' in p
                    or (p in backticked and len(p) >= 4) or re.match(r'[A-Z][a-z]+[A-Z]', p)):
                found.setdefault(p, 'ident')
            elif p.isalpha() and len(p) >= 4:
                words[low] = words.get(low, 0) + 1
    for w in sorted(words, key=lambda w: -words[w])[:MAX_WORDS]:
        found.setdefault(w, 'word')
    order = {'phrase': 0, 'ident': 1, 'word': 2}
    ranked = sorted(found.items(), key=lambda kv: (order[kv[1]], -len(kv[0])))
    return ranked[:MAX_TERMS]


def name_parts(term: str) -> set[str]:
    """Lower-case words of an identifier: snake_case, CamelCase and dotted parts."""
    spaced = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', term)
    return {w.lower() for w in re.split(r'[\s_.]+', spaced) if len(w) >= 3}


def grep(term: str, literal: bool) -> list[tuple[str, int, str]]:
    flags = ['-F'] if literal else ['-w', '-F']
    out = git('grep', '-n', '-I', *flags, '-e', term, '--', '*.py')
    hits = []
    for line in out.splitlines()[:400]:
        path, _, rest = line.partition(':')
        num, _, text = rest.partition(':')
        if num.isdigit():
            hits.append((path, int(num), text.strip()))
    return hits


def is_test(path: str) -> bool:
    name = path.rsplit('/', 1)[-1]
    return path.startswith(('tests/', 'test/')) or '/tests/' in path or name.startswith('test_') or name.endswith('_test.py')


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--query', required=True)
    args = ap.parse_args()
    terms = terms_from(args.query)
    if not terms:
        print('No usable words in the query. Pass function/class names, error messages or file names.')
        return
    py_files = git('ls-files', '*.py').split()
    n_files = max(1, len(py_files))
    score: dict[str, float] = defaultdict(float)
    matched: dict[str, set[str]] = defaultdict(set)
    lines: dict[str, list[tuple[int, int, str]]] = defaultdict(list)  # (priority, line, text)
    missing = []
    for term, kind in terms:
        hits = grep(term, kind == 'phrase')
        files = {h[0] for h in hits}
        if not files:
            if kind != 'word':
                missing.append(term)
            continue
        weight = math.log(1 + n_files / len(files)) * WEIGHT[kind]
        defn = re.compile(rf'^\s*(async\s+)?(def|class)\s+{re.escape(term)}\b')
        for path in files:
            score[path] += weight
            matched[path].add(term)
        for path, num, text in hits:
            prio = 0 if defn.match(text) else (1 if kind != 'word' else 2)
            if prio == 0:
                score[path] += weight  # defining file counts double
            lines[path].append((prio, num, text[:140]))
    # module names often name the concept (rich/ansi.py, rich/file_proxy.py): match query words to file names
    query_words = set()
    for term, _ in terms:
        query_words |= name_parts(term)
    for path in py_files:
        stem_words = set(re.split(r'[_/]+', path[:-3].lower())) - {'', 'src', 'lib'}
        hit = query_words & {w for w in stem_words if len(w) >= 3}
        if hit and os.path.basename(path) != '__init__.py':
            score[path] += 2.0 * len(hit)
            matched[path] |= {f'name:{w}' for w in hit}
    if not score:
        print('No matches in *.py for:', ', '.join(t for t, _ in terms))
        return
    ranked = sorted(score, key=lambda p: -score[p])
    src = [p for p in ranked if not is_test(p)][:TOP_FILES]
    tst = [p for p in ranked if is_test(p)][:3]
    print('Searched:', ', '.join(t for t, _ in terms))
    if missing:
        print('Not found:', ', '.join(missing))
    print('\nMost likely source files:')
    for p in src:
        print(f'\n{p}  (score {score[p]:.1f}; matches: {", ".join(sorted(matched[p]))})')
        seen = set()
        for prio, num, text in sorted(lines[p])[:LINES_PER_FILE * 3]:
            if num in seen:
                continue
            seen.add(num)
            print(f'  {num}: {text}')
            if len(seen) >= LINES_PER_FILE:
                break
    if tst:
        print('\nRelated test files (do not edit; use with check.py):', ', '.join(tst))
    print('\nNext: read_file the top file around the listed lines, then edit it.')


if __name__ == '__main__':
    main()
