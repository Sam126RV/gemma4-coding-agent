"""Replaces one snippet in a source file, tolerating indentation and whitespace differences.

run_skill_script(skill_name="swe", file_path="scripts/edit.py",
                 args={"path": "pkg/module.py", "old": "<exact lines to replace>", "new": "<replacement lines>"})

Tries an exact match first, then a line-by-line match that ignores leading/trailing whitespace and
re-indents the replacement to fit. Refuses to edit test files, refuses ambiguous matches (lists the line
numbers instead), and refuses edits that make a .py file fail to compile. Prints the resulting diff.
"""
import argparse
import difflib
import os
import subprocess
import sys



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


def fail(msg: str) -> None:
    print('EDIT FAILED:', msg)
    sys.exit(0)  # a normal exit, so the message reaches the model as output


def is_test(path: str) -> bool:
    name = os.path.basename(path)
    return path.startswith(('tests/', 'test/')) or '/tests/' in path or name.startswith('test_') or name.endswith('_test.py')


def indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(' \t'))


def reindent(new_lines: list[str], delta: int) -> list[str]:
    out = []
    for line in new_lines:
        if not line.strip():
            out.append(line)
        elif delta >= 0:
            out.append(' ' * delta + line)
        else:
            out.append(line[min(-delta, indent_of(line)):])
    return out


def strip_blank_edges(lines: list[str]) -> list[str]:
    while lines and not lines[0].strip():
        lines = lines[1:]
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    return lines


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # argparse prints to stderr; the model needs a readable stdout message
        fail(f'bad arguments ({message}). Call with args={{"path": "<file>", "old": "<exact lines>", "new": "<new lines>"}} '
             'as a JSON object. For code full of quotes or backslashes, edit fewer lines at a time.')


def replace_once(text: str, old: str, new: str) -> tuple[str | None, str]:
    """(new text, how) on a unique match; (None, reason) otherwise."""
    count = text.count(old)
    if count == 1:
        return text.replace(old, new, 1), 'exact match'
    if count > 1:
        starts, i = [], text.find(old)
        while i != -1:
            starts.append(text.count('\n', 0, i) + 1)
            i = text.find(old, i + 1)
        return None, f'"old" appears {count} times (lines {starts[:10]}). Add surrounding lines to make it unique.'
    file_lines = text.split('\n')
    old_lines = strip_blank_edges(old.split('\n'))
    key = [l.strip() for l in old_lines]
    n = len(old_lines)
    spots = [i for i in range(len(file_lines) - n + 1) if [l.strip() for l in file_lines[i:i + n]] == key]
    if len(spots) > 1:
        return None, f'"old" matches {len(spots)} places (lines {[s + 1 for s in spots[:10]]}). Add surrounding lines.'
    if not spots:
        return None, 'not found'
    i = spots[0]
    first_file = next(l for l in file_lines[i:i + n] if l.strip())
    first_old = next(l for l in old_lines if l.strip())
    new_lines = reindent(strip_blank_edges(new.split('\n')), indent_of(first_file) - indent_of(first_old))
    return '\n'.join(file_lines[:i] + new_lines + file_lines[i + n:]), f'matched ignoring indentation at line {i + 1}'


def main() -> None:
    ap = Parser()
    ap.add_argument('--path', '--file_path', '--filepath', dest='path', default='')
    ap.add_argument('--old', '--old_string', dest='old', default=None)
    ap.add_argument('--new', '--new_string', dest='new', default=None)
    a, extra = ap.parse_known_args()
    if not a.path:  # a path sent as a positional argument arrives after '--'
        a.path = next((x for x in extra if not x.startswith('-') and '.' in x), '')
    if not a.path or a.old is None or a.new is None:
        missing = [k for k, v in (('path', a.path), ('old', a.old), ('new', a.new)) if not v and v != '']
        ap.error(f'missing {", ".join(missing) or "path"}' + (f'; unexpected {extra[:3]}' if extra else ''))
    rel = a.path
    for prefix in (WS + '/', '/workspace/', './'):  # the model writes /workspace/... even when WS is elsewhere
        if rel.startswith(prefix):
            rel = rel[len(prefix):]
    full = os.path.join(WS, rel)
    if is_test(rel):
        fail(f'{rel} is a test file. Never edit tests; edit the source code instead.')
    if not os.path.isfile(full):
        fail(f'{rel} does not exist. Use locate.py or `git ls-files | grep <name>` to find the right path.')
    text = open(full, encoding='utf-8').read()
    if not a.old.strip():
        fail('"old" is empty. Copy the exact lines to replace from read_file output.')

    new_text, how = replace_once(text, a.old, a.new)
    if new_text is None and how == 'not found' and '\\\\' in a.old:
        # JSON escaping often doubles backslashes in regex/escape-heavy code: retry with them collapsed
        new_text, how = replace_once(text, a.old.replace('\\\\', '\\'), a.new.replace('\\\\', '\\'))
        if new_text is not None:
            how += ', after collapsing doubled backslashes'
    if new_text is None and how != 'not found':
        fail(how)
    if new_text is None:
        file_lines = text.split('\n')
        old_lines = strip_blank_edges(a.old.split('\n'))
        close = difflib.get_close_matches(old_lines[0].strip(), [l.strip() for l in file_lines], n=1, cutoff=0.6)
        hint = ''
        if close:
            at = next(i for i, l in enumerate(file_lines) if l.strip() == close[0])
            lo, hi = max(0, at - 2), min(len(file_lines), at + len(old_lines) + 2)
            hint = '\nClosest place in the file:\n' + '\n'.join(f'{k + 1}: {file_lines[k]}' for k in range(lo, hi))
        fail(f'"old" not found in {rel}, even ignoring indentation.{hint}\nCopy the lines exactly from read_file.')

    if rel.endswith('.py'):
        try:
            compile(new_text, rel, 'exec')
        except SyntaxError as e:
            ctx = new_text.split('\n')[max(0, (e.lineno or 1) - 3):(e.lineno or 1) + 2]
            fail(f'the edit would break the file: SyntaxError line {e.lineno}: {e.msg}. File NOT changed.\n'
                 + '\n'.join(ctx))
    with open(full, 'w', encoding='utf-8') as f:
        f.write(new_text)
    diff = subprocess.run(['git', '-C', WS, 'diff', '-U1', '--', rel], capture_output=True, text=True).stdout
    diff_lines = diff.splitlines()
    print(f'EDIT OK: {rel} ({how}).')
    print('\n'.join(diff_lines[:60]) + (f'\n... ({len(diff_lines) - 60} more diff lines)' if len(diff_lines) > 60 else ''))
    print('\nNext: run check.py.')


if __name__ == '__main__':
    main()
