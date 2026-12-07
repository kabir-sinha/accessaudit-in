# Diagrams

Drawn from the real code and checked by `tests/test_diagrams.py`: the ER diagram must match the real schema, every module and command named must exist, every component arrow must be a real import, and each diagram below must match its `.mmd` file. GitHub draws the `mermaid` blocks; each one has a text description first.

Shapes: in the use-case and data-flow diagrams, rectangles are people or outside systems, rounded shapes are use cases, circles are processes and cylinders are data stores. Dashed lines in the ER diagram are joins, not constraints.

## Use-case diagram

Who uses the tool and for what. The operator runs every command: building a target list from a register, auditing the demo site, checking detection against planted barriers, auditing real sites (one or many; manual runs only), the plain axe-core baseline and its comparison, comparing two waves, comparing two sectors, the RQ1 to RQ5 analysis, the anonymised export, drawing a blind labelling sample, measuring agreement, and browsing results locally. The labeller labels the sample in two blinded passes by hand. Readers read the reports and the analysis page. Only the real-site audits and the baseline touch a public website, and only its public pages.

Source: cli.py (every subcommand) and scripts/. File: [`use_case.mmd`](use_case.mmd).

```mermaid
flowchart LR
    %% Actors are roles, never names. Real-site use cases are run manually only.
    operator["Actor: operator"]
    labellers["Actor: labeller"]
    reader["Actor: reader of reports"]
    website["External: public website (read-only, public pages)"]
    subgraph system["AccessAudit-IN"]
        uc_build(["Build a target list: python scripts/build_targets.py"])
        uc_find(["Suggest pages from home pages: accessaudit find-pages (real sites: manual runs only)"])
        uc_demo(["Audit the demo site: accessaudit demo"])
        uc_bench(["Check detection on planted barriers: accessaudit bench"])
        uc_audit(["Audit one site: accessaudit audit (real sites: manual runs only)"])
        uc_batch(["Audit many sites: accessaudit batch (real sites: manual runs only)"])
        uc_baseline(["Run the plain axe-core baseline: python scripts/baseline_axe.py"])
        uc_compare(["Compare with plain axe-core: accessaudit compare"])
        uc_compare_rules(["Compare rules 1.0 and 1.1 on the same page loads: accessaudit compare-rules"])
        uc_combine(["Combine runs into an analysis database: accessaudit combine"])
        uc_diff(["Compare two waves: accessaudit diff"])
        uc_study(["Compare two sectors: accessaudit study"])
        uc_analyse(["Analyse RQ1 to RQ5: accessaudit analyse"])
        uc_export(["Export the anonymised dataset: accessaudit export"])
        uc_sample(["Draw a blind labelling sample: accessaudit sample"])
        uc_label(["Label the sample by hand"])
        uc_agreement(["Measure agreement and precision: accessaudit agreement"])
        uc_serve(["Browse results locally: accessaudit serve"])
        uc_check_output(["Check the generated pages: accessaudit check-output"])
        uc_print_figures(["Print-ready figures as PDF: accessaudit print-figures"])
        uc_read(["Read the report, change report and analysis page"])
    end
    operator --- uc_build
    operator --- uc_find
    operator --- uc_demo
    operator --- uc_bench
    operator --- uc_audit
    operator --- uc_batch
    operator --- uc_baseline
    operator --- uc_compare
    operator --- uc_compare_rules
    operator --- uc_combine
    operator --- uc_diff
    operator --- uc_study
    operator --- uc_analyse
    operator --- uc_export
    operator --- uc_sample
    operator --- uc_agreement
    operator --- uc_serve
    operator --- uc_check_output
    operator --- uc_print_figures
    labellers --- uc_label
    reader --- uc_read
    uc_find --- website
    uc_audit --- website
    uc_batch --- website
    uc_baseline --- website
```

## Data-flow diagram, level 0

The whole tool as one process. In: commands, targets and the pseudonym key from the operator; entity names, websites and a size measure from an official register saved as CSV; public pages, PDFs and robots.txt from public websites; labels from the labeller. Out: page and PDF requests to websites, at least 5 seconds apart per host; a blind labelling sheet to the labellers; reports, the change report, the analysis and the anonymised dataset to readers.

Source: ARCHITECTURE.md. File: [`dfd_0.mmd`](dfd_0.mmd).

```mermaid
flowchart LR
    %% Level 0: the whole tool is one process. Rectangles are external entities, the circle is the process.
    operator["Operator"]
    register["Official register (CSV, saved by the operator)"]
    website["Public websites"]
    labellers["Labeller"]
    readers["Readers"]
    P0(("0 AccessAudit-IN"))
    operator -->|"commands, targets, pseudonym key"| P0
    register -->|"entity names, websites, size measure"| P0
    P0 -->|"page and PDF requests, at least 5 s apart per host"| website
    website -->|"public pages, PDFs, robots.txt"| P0
    P0 -->|"blind labelling sheet"| labellers
    labellers -->|"labels"| P0
    P0 -->|"reports, change report, analysis, anonymised dataset"| readers
```

## Data-flow diagram, level 1

The eight processes inside the tool, each with the modules that carry it out. 1 builds the target list from the register into data store D1 (targets YAML and TODO CSV). 2 loads each confirmed target's page safely (robots.txt, delay, bot-protection check). 3 checks the page (axe-core, India rules, PDFs, verified fixes). 4 runs the keyboard journeys from their start pages. 5 scores pages and summarises the site. 6 stores the evidence in D2 (results.db). 7 builds the report and the dashboard and 8 the research outputs (comparison, waves, sectors, validation, analysis, figures), both reading D2 read-only and writing to D3 (the out folder) for readers; 8 also exchanges the blind sheet and labels with the labeller.

Source: targets.py, crawler.py, auditor.py, store.py, report.py, dashboard.py, analysis.py. File: [`dfd_1.mmd`](dfd_1.mmd).

```mermaid
flowchart LR
    %% Level 1: the processes inside AccessAudit-IN, with the modules that carry them out in brackets.
    %% Rectangles are external entities, circles are processes, cylinders are data stores.
    operator["Operator"]
    register["Official register (CSV)"]
    website["Public websites"]
    labellers["Labeller"]
    readers["Readers"]
    P1(("1 Build target list (targets)"))
    P2(("2 Load page safely (crawler, auditor)"))
    P3(("3 Check page (axe_runner, india_rules, docs_check, fixes)"))
    P4(("4 Run keyboard journeys (journey)"))
    P5(("5 Score and summarise (scoring)"))
    P6(("6 Store evidence (store)"))
    P7(("7 Report and browse (report, dashboard)"))
    P8(("8 Research outputs (compare, diff, study, validation, analysis, figures)"))
    D1[("D1 targets YAML and TODO CSV")]
    D2[("D2 results.db")]
    D3[("D3 out folder: HTML, CSV, SVG")]
    register -->|"rows"| P1
    operator -->|"group, source, download date"| P1
    P1 -->|"targets, TODO rows"| D1
    D1 -->|"confirmed targets"| P2
    P2 -->|"requests, at least 5 s apart"| website
    website -->|"pages, robots.txt"| P2
    P2 -->|"loaded page or exclusion"| P3
    website -->|"PDFs"| P3
    P2 -->|"start pages"| P4
    P3 -->|"findings, verified fixes, notes"| P5
    P4 -->|"journey results"| P5
    P5 -->|"site result"| P6
    P6 -->|"rows"| D2
    D2 -->|"runs read-only"| P7
    D2 -->|"runs read-only"| P8
    P7 -->|"report, dashboard pages"| D3
    P8 -->|"tables, figures, sheets"| D3
    P8 -->|"blind sheet"| labellers
    labellers -->|"labels"| P8
    D3 -->|"reports, analysis, dataset"| readers
```

## Component diagram: audit engine

The modules that audit a page. auditor.py runs one page and uses every check: crawler (robots.txt, delay, same site), axe_runner (axe-core), india_rules, journey (keyboard journeys), docs_check (PDFs), fixes (verified fix suggestions) and scoring. fixes re-runs axe_runner and india_rules to verify a fix; axe_runner uses wcag for the success-criteria catalogue; scoring and store build on models. config holds every tunable number and is used by almost every module, so it has no arrows. isolate.py runs a whole site in its own child process (batch and the baseline script), so a step that never returns cannot hang the run; pagejs.py gives every script run in a page a time limit.

Source: the import lines of every module (read with Python's ast in the test). File: [`component_engine.mmd`](component_engine.mmd).

```mermaid
flowchart LR
    %% Audit engine: auditor and the modules it uses. Arrows are real imports (checked by a test).
    %% config is used by almost every module, so it has no arrows.
    subgraph run["Runs one site"]
        isolate["isolate.py (one child process per site)"]
        auditor["auditor.py"]
    end
    subgraph checks["Checks"]
        crawler["crawler.py"]
        axe_runner["axe_runner.py"]
        india_rules["india_rules.py"]
        pagejs["pagejs.py (page scripts with a time limit)"]
        journey["journey.py"]
        docs_check["docs_check.py"]
        fixes["fixes.py"]
        scoring["scoring.py"]
    end
    subgraph data["Data and shared"]
        wcag["wcag.py"]
        models["models.py"]
        store["store.py (SQLite)"]
        config["config.py (used by most modules)"]
    end
    isolate --> auditor
    auditor --> pagejs
    auditor --> crawler
    auditor --> axe_runner
    auditor --> india_rules
    auditor --> journey
    auditor --> docs_check
    auditor --> fixes
    auditor --> scoring
    fixes --> axe_runner
    fixes --> india_rules
    axe_runner --> wcag
    scoring --> models
    store --> models
```

## Component diagram: commands, research and outputs

The modules around the engine, left to right from who calls to who is used. cli.py and the four scripts call the research modules: targets (target lists), validation (labelling and agreement), study (sector comparison), compare (plain axe-core baseline), diff (two waves) and analysis (RQ1 to RQ5), plus report, dashboard and bench. analysis builds on diff, study and figures; diff builds on compare; targets, validation, analysis and the dashboard read or write store; the dashboard reuses the report; report and figures take their colours from theme; bench uses demo_server. environment checks the installed versions against the lock file and records each run's software versions; cli and diff use it. store appears in both component diagrams.

Source: the import lines of every module (read with Python's ast in the test). File: [`component_research.mmd`](component_research.mmd).

```mermaid
flowchart LR
    %% Commands, research and outputs. Arrows are real imports (checked by a test); left to right = who uses whom.
    subgraph entry["Command line"]
        cli["cli.py"]
        script_convert_registers["scripts/convert_registers.py"]
        script_build_targets["scripts/build_targets.py"]
        script_targets_from_pages["scripts/targets_from_pages.py"]
        script_baseline_axe["scripts/baseline_axe.py"]
        script_make_showcase["scripts/make_showcase.py"]
        script_make_demo_pdfs["scripts/make_demo_pdfs.py"]
        script_privacy_scan["scripts/privacy_scan.py (standard library only)"]
        script_check_tracked["scripts/check_tracked.py (CI guard)"]
        script_check_test_count["scripts/check_test_count.py (CI guard)"]
        script_check_commit_messages["scripts/check_commit_messages.py (CI guard, commit-msg hook)"]
        script_install_hooks["scripts/install_hooks.py (pre-commit and commit-msg hooks)"]
    end
    subgraph research["Research"]
        registers["registers.py (register files to CSV)"]
        targets["targets.py"]
        page_finder["page_finder.py (page suggestions)"]
        validation["validation.py"]
        study["study.py"]
        compare["compare.py"]
        rules_compare["rules_compare.py (rules 1.0 vs 1.1, paired run)"]
        diff["diff.py"]
        analysis["analysis.py"]
    end
    subgraph outputs["Reports and UI"]
        report["report.py"]
        dashboard["dashboard.py"]
        figures["figures.py"]
        release_scan["release_scan.py (geo/PII scan of releases)"]
        numbers["numbers.py (numbers.json: every headline figure)"]
        labels["labels.py (plain labels, one decimal)"]
        guidance["guidance.py (who is affected, how to fix, glossary)"]
        selfcheck["selfcheck.py (generated pages: axe-core, AccessAudit-IN rules, Tab, zoom)"]
    end
    subgraph shared["Shared"]
        store["store.py (SQLite)"]
        theme["theme.py"]
        bench["bench.py"]
        demo_server["demo_server.py"]
        environment["environment.py (locked versions)"]
        ruleset["ruleset.py (rules version, R1)"]
    end
    cli --> targets
    cli --> page_finder
    cli --> validation
    cli --> study
    cli --> compare
    cli --> diff
    cli --> analysis
    cli --> report
    cli --> dashboard
    cli --> release_scan
    cli --> selfcheck
    cli --> figures
    cli --> bench
    script_convert_registers --> registers
    script_build_targets --> targets
    script_targets_from_pages --> targets
    script_baseline_axe --> targets
    script_make_showcase --> store
    targets --> store
    page_finder --> store
    validation --> store
    analysis --> store
    dashboard --> store
    diff --> compare
    analysis --> diff
    analysis --> study
    analysis --> figures
    figures --> theme
    report --> theme
    analysis --> numbers
    analysis --> labels
    figures --> labels
    report --> labels
    report --> numbers
    dashboard --> report
    bench --> demo_server
    cli --> environment
    diff --> environment
    environment --> ruleset
    numbers --> ruleset
    cli --> rules_compare
    rules_compare --> store
    rules_compare --> ruleset
    report --> guidance
```

## Sequence diagram: auditing one page

The order of calls in auditor.audit_page. The caller asks for one URL. The crawler checks robots.txt (a disallowed page ends here) and waits at least 5 seconds per host. The browser loads the page and waits until the network is idle and the page stops changing; a bot-protection page ends here and is excluded. axe-core then runs in every frame (frames it cannot reach become a coverage note), the India rules collect facts and decide, and each same-site PDF is checked. For each fixable violation a test fix is applied, the same rule is re-checked and the fix is undone; a failed undo marks later fixes not verified. Finally the page is scored and the PageResult goes back to the caller.

Source: auditor.py (audit_page). File: [`sequence_audit_page.mmd`](sequence_audit_page.mmd).

```mermaid
sequenceDiagram
    autonumber
    participant caller as Caller (audit_site or the baseline script)
    participant auditor as auditor.audit_page
    participant crawler
    participant page as Chromium page (Playwright)
    participant axe_runner
    participant india_rules
    participant docs_check
    participant fixes
    participant scoring
    caller->>auditor: audit_page(url, throttle)
    auditor->>crawler: allowed(url) checks robots.txt
    alt disallowed by robots.txt
        auditor-->>caller: PageResult with status skipped_robots
    end
    auditor->>crawler: throttle.wait(url), at least 5 s per host
    auditor->>page: goto, network idle, DOM quiet (_load)
    auditor->>auditor: looks_blocked(title, text)
    alt bot-protection page
        auditor-->>caller: PageResult with status blocked_by_protection (excluded)
    end
    auditor->>axe_runner: run_axe(page, url)
    axe_runner->>page: axe-core in every frame, WCAG 2.1 A/AA run
    axe_runner-->>auditor: findings, rules passed and failed, frames not reached
    auditor->>auditor: coverage_notes(meta)
    auditor->>india_rules: collect(page), then evaluate(facts)
    india_rules-->>auditor: IN-* findings
    loop each same-site PDF link
        auditor->>docs_check: analyse_pdf(bytes), then findings_for_pdf
    end
    auditor->>fixes: attach_fixes(page, findings)
    loop each fixable violation, up to the verification budget
        fixes->>page: apply the test fix
        fixes->>axe_runner: recheck_rule(page, rule, selector)
        fixes->>page: undo the test fix
    end
    fixes-->>auditor: page notes (a failed undo marks later fixes not verified)
    auditor->>scoring: page_score(failed rules)
    auditor-->>caller: PageResult (findings, score, notes, documents)
```

## Entity-relationship diagram of the SQLite store

The six tables of results.db with every column, type and primary key: runs (one per audit run, with the tool that made it and its software versions), sites (per run, keyed by run_id and site_id), pages, findings, journeys and documents (one row per PDF checked). The dashed lines are the joins the code makes, labelled with their columns: every table carries run_id and site_id, findings and documents join pages on page_url = final_url, and journey findings join journeys on page_url = url. SQLite declares no foreign keys for these; they are joins in the code, not database constraints.

Source: store.SCHEMA. File: [`er.mmd`](er.mmd).

```mermaid
erDiagram
    runs ||..o{ sites : "run_id"
    sites ||..o{ pages : "run_id, site_id"
    sites ||..o{ journeys : "run_id, site_id"
    pages ||..o{ findings : "run_id, site_id, page_url = final_url"
    journeys ||..o{ findings : "run_id, site_id, page_url = url"
    pages ||..o{ documents : "run_id, site_id, page_url = final_url"
    sites ||..o{ ledger : "run_id, site_id"
    runs {
        TEXT run_id PK
        TEXT started_at
        TEXT tool_version
        TEXT axe_version
        TEXT notes
        TEXT browser
        TEXT tool
        TEXT env_json
    }
    sites {
        TEXT run_id PK
        TEXT site_id PK
        TEXT name
        TEXT sector
        TEXT started_at
        TEXT summary_json
        TEXT finished_at
        TEXT subgroup
        TEXT replaces
        INTEGER retried
    }
    pages {
        TEXT run_id
        TEXT site_id
        TEXT url
        TEXT final_url
        TEXT status
        TEXT error
        TEXT title
        TEXT lang
        REAL score
        INTEGER n_rules_passed
        INTEGER n_rules_failed
        TEXT role
        TEXT notes
        TEXT snapshot
        INTEGER blocked_requests
    }
    findings {
        TEXT run_id
        TEXT site_id
        TEXT page_url
        TEXT rule_id
        TEXT source
        TEXT outcome
        TEXT impact
        TEXT wcag
        TEXT selector
        TEXT snippet
        TEXT message
        TEXT fix_json
    }
    journeys {
        TEXT run_id
        TEXT site_id
        TEXT goal
        TEXT url
        TEXT status
        TEXT reason
        INTEGER tabs_used
        TEXT steps_json
    }
    documents {
        TEXT run_id
        TEXT site_id
        TEXT page_url
        TEXT url
        INTEGER ok
        TEXT error
        INTEGER pages
        INTEGER tagged
        INTEGER marked
        INTEGER has_text
        INTEGER text_errors
        INTEGER lang_set
        INTEGER title_set
    }
    ledger {
        TEXT run_id
        TEXT site_id
        INTEGER item
        TEXT kind
        TEXT url
        TEXT status
        TEXT finished_at
    }
```
