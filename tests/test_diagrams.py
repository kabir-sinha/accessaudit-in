"""B7: the diagrams in docs/diagrams/ are checked against the real code, so they cannot drift (no browser, no network)."""
import ast
import importlib
import importlib.util
import re
import sqlite3
from pathlib import Path

import pytest

from accessaudit import store

ROOT = Path(__file__).resolve().parents[1]
DIAGRAMS = ROOT / "docs" / "diagrams"
TYPES = ("flowchart", "graph", "sequenceDiagram", "erDiagram")
ER_LINK = re.compile(r"[|}o]{1,2}(?:--|\.\.)[|{o]{1,2}")          # ER cardinality marks such as ||..o{


def _mmd_files():
    return sorted(DIAGRAMS.glob("*.mmd"))


def _lines(path: Path) -> list[str]:
    """Diagram lines without blank lines and %% comments."""
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("%%")]


# ---------------------------------------------------------------- syntax sanity on every diagram
def balanced(text: str) -> bool:
    """()[]{} balanced outside double-quoted labels (ER cardinality marks are not brackets)."""
    pairs, stack, quoted = {")": "(", "]": "[", "}": "{"}, [], False
    for ch in ER_LINK.sub(" ", text):
        if ch == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif ch in "([{":
            stack.append(ch)
        elif ch in ")]}":
            if not stack or stack.pop() != pairs[ch]:
                return False
    return not stack and not quoted


def test_balance_checker_catches_mistakes():
    assert balanced('A["label (with) [brackets]"] --> B(ok)') and balanced("runs ||..o{ sites : \"run_id\"")
    assert not balanced("A[open --> B") and not balanced("A(x]") and not balanced('A["unclosed')


@pytest.mark.parametrize("path", _mmd_files(), ids=lambda p: p.name)
def test_every_diagram_has_a_valid_type_and_balanced_brackets(path):
    lines = _lines(path)
    assert lines, f"{path.name} is empty"
    assert lines[0].split()[0] in TYPES, lines[0]
    assert balanced("\n".join(lines)), path.name


# ---------------------------------------------------------------- ER diagram == the real SQLite schema
def _real_schema() -> dict[str, dict[str, tuple[str, bool]]]:
    con = sqlite3.connect(":memory:")
    con.executescript(store.SCHEMA)
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    return {t: {r[1]: (r[2], bool(r[5])) for r in con.execute(f"PRAGMA table_info({t})")} for t in tables}


def _er_diagram() -> tuple[dict[str, dict[str, tuple[str, bool]]], list[tuple[str, str, str]]]:
    text = (DIAGRAMS / "er.mmd").read_text(encoding="utf-8")
    entities = {}
    for name, body in re.findall(r"^\s*(\w+)\s*\{\s*$(.*?)^\s*\}\s*$", text, flags=re.M | re.S):
        cols = {}
        for line in body.strip().splitlines():
            parts = line.split()
            cols[parts[1]] = (parts[0], "PK" in parts[2:])
        entities[name] = cols
    links = re.findall(r'^\s*(\w+)\s+' + ER_LINK.pattern + r'\s+(\w+)\s*:\s*"([^"]+)"', text, flags=re.M)
    return entities, links


def test_er_diagram_matches_the_real_schema_exactly():
    real, (drawn, _) = _real_schema(), _er_diagram()
    assert set(drawn) == set(real), "tables missing or extra in er.mmd"
    for table, cols in real.items():
        assert list(drawn[table]) == list(cols), f"{table}: columns missing, extra or out of order"
        for col, (typ, pk) in cols.items():
            assert drawn[table][col] == (typ, pk), f"{table}.{col}: type or primary key differs"


def test_er_links_join_on_columns_that_exist():
    real, (_, links) = _real_schema(), _er_diagram()
    assert links, "no relationships drawn"
    for a, b, label in links:
        assert a in real and b in real, (a, b)
        for name in re.findall(r"[a-z_]+", label):
            assert name in real[a] or name in real[b], f"{a} - {b}: {name!r} is not a column of either table"


# ---------------------------------------------------------------- component and sequence diagrams == the real modules
SEQUENCE_OUTSIDE = {"caller", "page"}          # the two participants that are not modules: the caller and the browser


def _module_file(node_id: str) -> Path:
    if node_id.startswith("script_"):
        return ROOT / "scripts" / f"{node_id[len('script_'):]}.py"
    return ROOT / "accessaudit" / f"{node_id}.py"


def _all_modules() -> set[str]:
    pkg = {p.stem for p in (ROOT / "accessaudit").glob("*.py") if p.stem != "__init__"}   # __init__: package marker
    return pkg | {f"script_{p.stem}" for p in (ROOT / "scripts").glob("*.py")}


def imported_modules(node_id: str) -> set[str]:
    """accessaudit modules a file imports (relative imports in the package, `from accessaudit import ...` in scripts)."""
    modules = {p.stem for p in (ROOT / "accessaudit").glob("*.py")}
    found = set()
    for n in ast.walk(ast.parse(_module_file(node_id).read_text(encoding="utf-8"))):
        if isinstance(n, ast.ImportFrom):
            base = n.module or ""
            if n.level == 1 or base == "accessaudit" or base.startswith("accessaudit."):
                sub = base.split(".")[-1] if n.level == 0 and base != "accessaudit" else (base if n.level else "")
                found |= {sub} if sub and sub in modules else {a.name for a in n.names if a.name in modules}
    return found


COMPONENT_FILES = ("component_engine.mmd", "component_research.mmd")


def _component_file(name: str):
    text = (DIAGRAMS / name).read_text(encoding="utf-8")
    defined = re.findall(r'^\s*(\w+)\["', text, flags=re.M)
    edges = re.findall(r"^\s*(\w+)\s*-->\s*(\w+)\s*$", text, flags=re.M)
    return defined, edges


def _component():
    """Both component diagrams together: every module drawn, every arrow."""
    nodes, edges = set(), []
    for name in COMPONENT_FILES:
        defined, e = _component_file(name)
        nodes |= set(defined)
        edges += e
    return nodes, edges


@pytest.mark.parametrize("name", COMPONENT_FILES)
def test_each_component_diagram_draws_a_module_once_and_links_only_its_own_boxes(name):
    defined, edges = _component_file(name)
    assert len(defined) == len(set(defined)), f"{name}: a module is drawn twice"
    for src, dst in edges:
        assert src in defined and dst in defined, f"{name}: {src} --> {dst} points outside this diagram"
    assert (DIAGRAMS / name).read_text(encoding="utf-8").startswith("flowchart LR")


def test_component_diagram_shows_every_module_and_nothing_else():
    nodes, _ = _component()
    assert nodes == _all_modules(), (f"not drawn: {sorted(_all_modules() - nodes)}; "
                                     f"drawn but not a module: {sorted(nodes - _all_modules())}")


def test_every_component_arrow_is_a_real_import():
    _, edges = _component()
    assert len(edges) >= 30
    for src, dst in edges:
        assert dst in imported_modules(src), f"{src} --> {dst}: {src} does not import {dst}"


def test_import_reader_sees_relative_and_script_imports():
    assert {"crawler", "axe_runner", "fixes"} <= imported_modules("auditor")
    assert {"targets", "config"} <= imported_modules("script_build_targets")


def test_sequence_participants_are_real_modules_and_messages_call_real_functions():
    text = (DIAGRAMS / "sequence_audit_page.mmd").read_text(encoding="utf-8")
    participants = re.findall(r"^\s*participant\s+(\w+)", text, flags=re.M)
    assert set(participants) - SEQUENCE_OUTSIDE <= _all_modules()
    calls = re.findall(r"^\s*\w+->>(\w+):\s*(\w+)\(", text, flags=re.M)
    assert len(calls) >= 8
    for target, func in calls:
        if target in SEQUENCE_OUTSIDE:
            continue
        mod = importlib.import_module(f"accessaudit.{target}")
        assert hasattr(mod, func), f"accessaudit.{target} has no {func}"


# ---------------------------------------------------------------- use-case and DFD diagrams
def _cli_commands() -> set[str]:
    return set(re.findall(r'add_parser\("([a-z-]+)"', (ROOT / "accessaudit" / "cli.py").read_text(encoding="utf-8")))


def test_use_case_diagram_covers_exactly_the_real_commands_and_scripts():
    text = (DIAGRAMS / "use_case.mmd").read_text(encoding="utf-8")
    drawn = set(re.findall(r"accessaudit ([a-z-]+)", text))
    assert drawn == _cli_commands(), (f"not drawn: {sorted(_cli_commands() - drawn)}; "
                                      f"not a command: {sorted(drawn - _cli_commands())}")
    for script in re.findall(r"python (scripts/\w+\.py)", text):
        assert (ROOT / script).is_file(), script


# Made-up name, checked everywhere, so the test still runs in CI, where the git-ignored scan list does not exist.
FALLBACK_TERMS = ["asha example"]


@pytest.mark.parametrize("name", ["use_case.mmd", "dfd_0.mmd", "dfd_1.mmd"])
def test_people_appear_as_roles_only(name):
    """No term from the git-ignored private scan list (read by scripts/privacy_scan.py), and no word of 4 or more
    letters from one, appears in the diagram. Terms are never printed: a failure names only the diagram."""
    spec = importlib.util.spec_from_file_location("privacy_scan", ROOT / "scripts" / "privacy_scan.py")
    scan = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scan)
    terms = (scan.load_terms() or []) + FALLBACK_TERMS
    text = (DIAGRAMS / name).read_text(encoding="utf-8")
    full = any("personal term matched" in scan.scan_line(line, terms) for line in text.splitlines())
    words = {w for term in terms for w in re.findall(r"[^\W\d_]+", term.lower()) if len(w) >= 4}
    low = text.lower()
    part = any(re.search(rf"(?<![^\W\d_]){re.escape(w)}(?![^\W\d_])", low) for w in words)
    if full or part:
        pytest.fail(f"{name} names a person; use roles only", pytrace=False)


def test_dfd_level_1_names_only_real_modules():
    text = (DIAGRAMS / "dfd_1.mmd").read_text(encoding="utf-8")
    named = {m.strip() for label in re.findall(r'\(\("\d [^"(]*\(([^)]*)\)"\)\)', text) for m in label.split(",")}
    assert len(named) >= 15 and named <= _all_modules(), sorted(named - _all_modules())


# ---------------------------------------------------------------- README: description first, then the exact diagram
def test_readme_embeds_every_diagram_exactly_after_a_text_description():
    readme = (DIAGRAMS / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```mermaid\n(.*?)\n```", readme, flags=re.S)
    assert len(blocks) == len(_mmd_files())
    for path in _mmd_files():
        body = path.read_text(encoding="utf-8").rstrip("\n")
        assert body in blocks, f"{path.name}: the README copy differs from the file"
        before = readme[:readme.index("```mermaid\n" + body)]
        section = before[before.rindex("\n## "):]
        prose = [ln for ln in section.splitlines()[1:] if ln.strip() and not ln.startswith(("Source:", "#"))]
        assert prose and len(" ".join(prose)) >= 200, f"{path.name}: needs a text description before the diagram"
