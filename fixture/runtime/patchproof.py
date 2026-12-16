"""PatchProof: a local, trusted-project Python boundary test experiment."""
import argparse
import ast
import difflib
import html
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass

OPS = {ast.Gt: (">", ">="), ast.GtE: (">=", ">"), ast.Lt: ("<", "<="), ast.LtE: ("<=", "<")}


@dataclass(frozen=True)
class Candidate:
    line: int
    column: int
    old: str
    new: str
    probe: str


def candidates(before, current):
    old_lines = before.splitlines()
    lines = current.splitlines()
    changed = set()
    for kind, _, _, start, end in difflib.SequenceMatcher(None, old_lines, lines, autojunk=False).get_opcodes():
        if kind in ("insert", "replace"):
            changed.update(range(start + 1, end + 1))
    items = []
    for node in ast.walk(ast.parse(current)):
        if not isinstance(node, ast.Compare) or node.lineno not in changed or node.end_lineno != node.lineno:
            continue
        if len(node.ops) != 1 or type(node.ops[0]) not in OPS:
            continue
        left, right = node.left, node.comparators[0]
        if not isinstance(left, ast.Name) or not isinstance(right, ast.Constant) or type(right.value) is not int:
            continue
        raw = lines[node.lineno - 1].encode("utf-8")
        old, new = OPS[type(node.ops[0])]
        match = re.fullmatch(rb"\s*(" + old.encode() + rb")\s*", raw[left.end_col_offset:right.col_offset])
        if match:
            col = left.end_col_offset + match.start(1)
            items.append(Candidate(node.lineno, col, old, new, f"{left.id} = {right.value}"))
    return sorted(items, key=lambda c: (c.line, c.column))


def mutate(source, c):
    lines = source.splitlines(keepends=True)
    raw = lines[c.line - 1].encode("utf-8")
    i, j = c.column, c.column + len(c.old)
    lines[c.line - 1] = (raw[:i] + c.new.encode() + raw[j:]).decode("utf-8")
    return "".join(lines)


def ignored(folder, names):
    exclude = {".git", ".venv", "venv", "__pycache__", ".tox", ".env", ".pytest_cache"}
    return [n for n in names if n in exclude or (pathlib.Path(folder) / n).is_symlink()]


def run_suite(root, relative, override=None):
    """Fresh copy prevents touching the checkout; it is NOT an execution sandbox."""
    with tempfile.TemporaryDirectory(prefix="patchproof-") as temp:
        copy = pathlib.Path(temp) / "workspace"
        shutil.copytree(root, copy, ignore=ignored)
        if override is not None:
            (copy / relative).write_text(override, encoding="utf-8")
        try:
            result = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover"],
                                    cwd=copy, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, errors="replace", timeout=15, check=False)
        except subprocess.TimeoutExpired:
            return "INCONCLUSIVE", 0, "Test suite exceeded 15 seconds."
    summary = re.findall(r"(?m)^Ran (\d+) tests? in ", result.stdout)
    count = int(summary[-1]) if summary else 0
    skips = re.findall(r"(?m)^OK \(skipped=(\d+)\)", result.stdout)
    if count and skips and int(skips[-1]) == count:
        count = 0
    if count and result.returncode == 0:
        return "PASS", count, result.stdout
    failure_summary = re.search(r"(?m)^FAILED \((.+)\)$", result.stdout)
    if count and result.returncode == 1 and failure_summary and re.fullmatch(r"failures=\d+(?:, skipped=\d+)?", failure_summary[1]):
        return "FAIL", count, result.stdout
    return "INCONCLUSIVE", count, result.stdout


def render(path, filename, count, rows):
    esc = html.escape
    cards = "".join(f"""<article><span class="{status.lower()}">{status}</span>
    <h2>{esc(filename)}:{c.line} <small>{esc(c.old)} → {esc(c.new)}</small></h2>
    <p>Try the exact boundary: <code>{esc(c.probe)}</code>.</p>
    <details><summary>Test output</summary><pre>{esc(log)}</pre></details></article>"""
    for c, status, log in rows)
    missed = sum(status == "MISSED" for _, status, _ in rows)
    path.write_text(f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>PatchProof · Boundary check</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#101418;color:#f4f4ef;font:16px/1.55 system-ui}}
main{{max-width:790px;margin:auto;padding:8vh 6vw}} header{{color:#9ab7a0;letter-spacing:.2em;text-transform:uppercase}}
h1{{font-size:clamp(36px,7vw,68px);line-height:1.05;letter-spacing:-.06em;margin:.25em 0}} p{{color:#c5ceca}}
article{{margin:18px 0;padding:24px;border:1px solid #3b4e44;border-radius:16px;background:#18211d}}
article span{{font-weight:700;letter-spacing:.14em;font-size:.8em;color:#c9dfbf}} article span.missed{{color:#ffd388}}
h2{{overflow-wrap:anywhere}} small{{font-family:monospace;color:#b8d2bd;margin-left:.4em}}
code,pre{{background:#101418;padding:.25em .45em;border-radius:.3em}} pre{{overflow:auto;padding:1em}}
footer{{margin-top:30px;color:#a9b6ad;font-size:.9em}}
</style><main><header>PatchProof / Python prototype</header><h1>Green is not proof.</h1>
<p>Baseline: <strong>{count} discovered tests</strong>, suite passed. Checked {len(rows)} changed boundaries; <strong>{missed} survived</strong>.</p>
{cards or '<p>No supported changed boundaries in this file.</p>'}
<footer>MISSED means the test suite also passed with this deliberate mutation. It does not prove a production bug.
CAUGHT means an assertion failed. INCONCLUSIVE means the rerun could not be classified.</footer></main></html>""",
                    encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=pathlib.Path, help="Trusted checkout; unittest executes its code")
    parser.add_argument("file", type=pathlib.Path, help="Python file relative to the checkout")
    parser.add_argument("before", type=pathlib.Path, help="UTF-8 snapshot of that file before the patch")
    parser.add_argument("--html", type=pathlib.Path, help="Optional static report path outside tested code")
    args = parser.parse_args()
    root = args.project.resolve()
    target = (root / args.file).resolve()
    try:
        relative = target.relative_to(root)
        if target.suffix != ".py" or ignored(str(target.parent), [target.name]):
            raise ValueError("Expected a Python file in the trusted checkout.")
        if not root.is_dir() or root == pathlib.Path(root.anchor):
            raise ValueError("Expected a project directory, not a filesystem root.")
        before = args.before.read_text(encoding="utf-8")
        source = target.read_text(encoding="utf-8")
        selected = candidates(before, source)
        if len(selected) > 12:
            raise ValueError("Prototype supports up to 12 candidates; try a smaller patch.")
        verdict, count, log = run_suite(root, relative)
        if verdict != "PASS":
            sys.exit(f"Cannot establish a passing, nonempty baseline.\n{log}")
        print(f"Baseline: suite passed ({count} discovered tests)")
        rows = []
        for c in selected:
            verdict, n, log = run_suite(root, relative, mutate(source, c))
            status = {"PASS": "MISSED", "FAIL": "CAUGHT"}.get(verdict, "INCONCLUSIVE") if n == count else "INCONCLUSIVE"
            print(f"{status:12} {relative}:{c.line}  {c.old} → {c.new}  | try {c.probe}")
            rows.append((c, status, log))
        if not rows:
            print("No supported changed boundaries.")
        if args.html:
            render(args.html, str(relative), count, rows)
        return 0
    except SystemExit as e:
        print(e, file=sys.stderr)
        return 2
    except (ValueError, SyntaxError, OSError, shutil.Error) as e:
        print(f"PatchProof: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
