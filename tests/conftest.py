import pytest

from accessaudit import config, crawler


@pytest.fixture(autouse=True)
def sites_in_this_process(monkeypatch):
    """batch and the baseline script run each site in a child process (config.ISOLATE_SITES, isolate.py). Most tests
    replace functions inside the test process (a fake audit_site, the session's browser), which a child would not
    see, so they run sites here. tests/test_isolate.py and the isolated variants of the batch tests switch it back on."""
    monkeypatch.setattr(config, "ISOLATE_SITES", False)


@pytest.fixture(autouse=True)
def made_up_pseudonym_key(monkeypatch):
    """Reports and analyses are pseudonymised by default (U5) and need the key. Every test gets a made-up one, so no
    test can ever use a real key from the shell; tests of the refusal without a key remove it themselves."""
    monkeypatch.setenv("ACCESSAUDIT_PSEUDONYM_KEY", "test-key-only")


@pytest.fixture(scope="session")
def server():
    from accessaudit.demo_server import DemoServer
    with DemoServer() as s:
        yield s


@pytest.fixture(scope="session")
def browser():
    from accessaudit.auditor import open_browser
    with open_browser() as b:
        yield b


@pytest.fixture(scope="session")
def demo_site(server, browser):
    """One full audit of the demo site, shared by all integration tests."""
    from accessaudit.auditor import audit_site
    from accessaudit.bench import demo_target
    crawler.clear_cache()
    return audit_site(browser, demo_target(server.base), delay=0)


@pytest.fixture(scope="session")
def demo_paired(server, browser):
    """One paired audit of the demo site (rules 1.0, with the rules-1.1 result as .paired), for the bench tests."""
    from accessaudit.auditor import audit_site
    from accessaudit.bench import demo_target
    crawler.clear_cache()
    return audit_site(browser, demo_target(server.base), delay=0, rules="paired")


def pre_wave1(schema: str) -> str:
    """store.SCHEMA as it was before the wave-1 columns (site end time, subgroup, replacement, retried; blocked
    requests per page) and the ledger table: the starting point for tests that build an older database."""
    for added in (",\n                                  finished_at TEXT DEFAULT '', subgroup TEXT DEFAULT '', "
                  "replaces TEXT DEFAULT '',\n                                  retried INTEGER DEFAULT 0",
                  ",\n                                  blocked_requests INTEGER DEFAULT 0"):
        assert added in schema, "store.SCHEMA changed: update pre_wave1()"
        schema = schema.replace(added, "")
    return schema.split("CREATE TABLE IF NOT EXISTS ledger")[0]
