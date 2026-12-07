"""Helper scripts in scripts/ (imported by path: scripts/ is not a package)."""
import importlib.util
from pathlib import Path

from accessaudit import store
from accessaudit.models import PageResult, SiteResult

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_make_showcase_builds_demo_plus_made_up_sites(tmp_path):
    demo_db = tmp_path / "demo.db"
    con = store.connect(demo_db)
    demo = SiteResult(site_id="demo-bank", name="Demo Bank", sector="demo", started_at="2026-10-05T10:00",
                      pages=[PageResult(url="http://127.0.0.1/", final_url="http://127.0.0.1/", title="Home",
                                        status="ok", score=84.8)], summary={"site_score": 84.8})
    store.save_site(con, store.new_run(con), demo)
    con.close()
    showcase = _load("make_showcase")
    out = tmp_path / "showcase" / "results.db"
    assert showcase.main(["--demo-db", str(demo_db), "--out", str(out)]) == 0
    con = store.connect_readonly(out)
    runs = store.list_runs(con)
    assert len(runs) == 1 and runs[0]["n_sites"] == 1 + len(showcase.MADE_UP)
    sectors = {r[0] for r in con.execute("SELECT sector FROM sites")}
    assert sectors == {"demo", "regulated_finance", "government"}
    hosts = [r[0] for r in con.execute("SELECT url FROM pages WHERE site_id != 'demo-bank'")]
    assert all(".test/" in h for h in hosts)                        # made-up sites use the reserved .test domain
    assert showcase.main(["--demo-db", str(demo_db), "--out", str(out)]) == 0   # rebuild replaces, not appends
    assert len(store.list_runs(store.connect_readonly(out))) == 1


def test_make_showcase_needs_the_demo_database(tmp_path, capsys):
    showcase = _load("make_showcase")
    assert showcase.main(["--demo-db", str(tmp_path / "missing.db"), "--out", str(tmp_path / "o.db")]) == 2
    assert "accessaudit demo" in capsys.readouterr().err
