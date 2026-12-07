"""Validation maths: how far can the automated findings be trusted? (FR13)

Two people label the same sample of findings independently (barrier / not_barrier / unsure).
- Cohen's kappa measures how much they agree *beyond chance*:
      kappa = (po - pe) / (1 - pe)
  po = share of items with the same label; pe = agreement expected if both labelled at random with their own
  label frequencies. Sources: McHugh 2012 (Biochemia Medica 22(3):276-282) for the formula and the wording of
  the scale; McGinn et al. 2004 (CMAJ 171(11):1369-1373) for the worked example used in the tests.
- Precision of a rule = confirmed barriers / (confirmed barriers + confirmed non-barriers), reported with a
  Wilson score interval (NIST/SEMATECH e-Handbook of Statistical Methods, section 7.2.4.1).
All functions are pure, so they are unit-tested without a browser.
"""
from __future__ import annotations

import math
import random
from collections import Counter

from . import config

LABELS = ("barrier", "not_barrier", "unsure")
DECISIVE = ("barrier", "not_barrier")


def cohen_kappa(a: list[str], b: list[str]) -> dict:
    """Agreement of two raters on the same items, any set of categories."""
    if len(a) != len(b):
        raise ValueError("both raters must label the same items")
    n = len(a)
    cats = sorted(set(a) | set(b))
    matrix = {(x, y): 0 for x in cats for y in cats}
    for x, y in zip(a, b):
        matrix[(x, y)] += 1
    if n == 0:
        return {"n": 0, "po": None, "pe": None, "kappa": None, "categories": cats, "matrix": matrix,
                "note": "No items labelled by both raters."}
    po = sum(matrix[(c, c)] for c in cats) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[c] * cb[c] for c in cats) / (n * n)
    if math.isclose(pe, 1.0):
        # Both raters used one and the same label for everything: chance explains all agreement, kappa is 0/0.
        return {"n": n, "po": po, "pe": pe, "kappa": None, "categories": cats, "matrix": matrix,
                "note": "Kappa is undefined: both raters used a single, identical label for every item."}
    return {"n": n, "po": po, "pe": pe, "kappa": (po - pe) / (1 - pe), "categories": cats, "matrix": matrix}


def kappa_bootstrap_ci(a: list[str], b: list[str], n: int = config.BOOTSTRAP_N,
                       seed: int = config.VALIDATION_SEED) -> tuple[float, float] | None:
    """Percentile 95% CI for kappa: resample items (pairs of labels) with replacement.
    Resamples where kappa is undefined are skipped; None if too few remain to be meaningful."""
    if len(a) < 2:
        return None
    rng = random.Random(seed)
    pairs = list(zip(a, b))
    ks = []
    for _ in range(n):
        sample = [rng.choice(pairs) for _ in pairs]
        k = cohen_kappa([x for x, _ in sample], [y for _, y in sample])["kappa"]
        if k is not None:
            ks.append(k)
    if len(ks) < n // 2:
        return None
    ks.sort()
    return ks[int(0.025 * len(ks))], ks[int(0.975 * len(ks)) - 1]


def wilson_interval(k: int, n: int, z: float = config.Z_95) -> tuple[float, float] | None:
    """Wilson score interval for a proportion k/n (NIST e-Handbook 7.2.4.1).

    z is a parameter on purpose: reports use z = 1.96 (two-sided 95%, config.Z_95). The NIST worked example
    (p-hat 0.13, N = 200, lower limit 0.09577) is a *one-sided* 95% bound, which uses z = 1.645; the unit test
    passes that z to reproduce NIST's number exactly. Unlike the simple p +/- z*SE interval, Wilson's never leaves
    [0, 1] and stays sensible for small n or p near 0 or 1 - typical for per-rule precision.
    """
    if n <= 0:
        return None
    if not 0 <= k <= n:
        raise ValueError("need 0 <= k <= n")
    p = k / n
    z2 = z * z
    centre = p + z2 / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n))
    denom = 1 + z2 / n
    low, high = (centre - half) / denom, (centre + half) / denom
    # At k = 0 and k = n the formula gives exactly 0 and 1; return them exactly (no 0.9999999999999999).
    return (0.0 if k == 0 else max(0.0, low)), (1.0 if k == n else min(1.0, high))


# McHugh 2012, Table 3: 0-.20 none, .21-.39 minimal, .40-.59 weak, .60-.79 moderate, .80-.90 strong,
# above .90 almost perfect. Checked from the top: the first band whose lower bound kappa reaches wins.
_KAPPA_SCALE = [(0.905, "almost perfect"), (0.80, "strong"), (0.60, "moderate"), (0.40, "weak"), (0.21, "minimal")]


def kappa_label(k: float | None) -> str:
    """Plain-language agreement level for a kappa value (negative values: no agreement)."""
    if k is None:
        return "undefined"
    for lower, word in _KAPPA_SCALE:
        if round(k, 2) >= lower:
            return word
    return "none"


# ---------------------------------------------------------------- sampling + labelling sheet
SHEET_BLIND = ["item_id", "sector", "site_id", "page_url", "rule_id", "source", "wcag", "selector", "snippet",
               "message", "label", "notes"]
SHEET_UNBLIND = SHEET_BLIND[:5] + ["outcome", "impact"] + SHEET_BLIND[5:]
KEY_COLUMNS = ["item_id", "rule_id", "outcome", "impact"]


def stratified_page_sample(pages: list[dict], per_sector: int, seed: int) -> list[dict]:
    """Up to `per_sector` audited pages from each sector, chosen at random with a fixed seed.
    Inputs are sorted first, so the same database and seed always give the same sample."""
    rng = random.Random(seed)
    by_sector: dict[str, list[dict]] = {}
    for p in sorted(pages, key=lambda p: (p["sector"], p["site_id"], p["url"])):
        by_sector.setdefault(p["sector"], []).append(p)
    chosen = []
    for sector in sorted(by_sector):
        group = by_sector[sector]
        chosen += group if len(group) <= per_sector else rng.sample(group, per_sector)
    return chosen


def build_sheet(con, run_id: str, per_sector: int = config.VALIDATION_PAGES_PER_SECTOR,
                seed: int = config.VALIDATION_SEED, include_advisory: bool = False) -> tuple[list[dict], dict]:
    """Rows to label (one per finding on the sampled pages) and a manifest describing the sample."""
    pages = [{"site_id": r[0], "sector": r[1], "url": r[2]} for r in con.execute(
        "SELECT p.site_id, s.sector, p.final_url FROM pages p JOIN sites s ON s.run_id = p.run_id AND s.site_id = p.site_id"
        " WHERE p.run_id = ? AND p.status = 'ok' AND p.final_url != ''", (run_id,))]
    sample = stratified_page_sample(pages, per_sector, seed)
    outcomes = ("violation", "needs_review", "advisory") if include_advisory else ("violation", "needs_review")
    rows = []
    for p in sample:
        for r in con.execute(
                f"SELECT rowid, rule_id, source, outcome, impact, wcag, selector, snippet, message FROM findings"
                f" WHERE run_id = ? AND site_id = ? AND page_url = ? AND outcome IN ({','.join('?' * len(outcomes))})"
                f" ORDER BY rowid", (run_id, p["site_id"], p["url"], *outcomes)):
            snippet = (r[7] or "")
            if len(snippet) > config.VALIDATION_SNIPPET_CHARS:
                snippet = snippet[:config.VALIDATION_SNIPPET_CHARS] + " …"
            rows.append({"item_id": f"F{r[0]}", "sector": p["sector"], "site_id": p["site_id"], "page_url": p["url"],
                         "rule_id": r[1], "source": r[2], "outcome": r[3], "impact": r[4], "wcag": r[5] or "",
                         "selector": r[6] or "", "snippet": snippet, "message": r[8] or "", "label": "", "notes": ""})
    per = Counter(p["sector"] for p in sample)
    manifest = {"run_id": run_id, "seed": seed, "pages_per_sector": per_sector, "include_advisory": include_advisory,
                "pages_available": dict(Counter(p["sector"] for p in pages)), "pages_sampled": dict(per),
                "pages": [{"sector": p["sector"], "site_id": p["site_id"], "url": p["url"]} for p in sample],
                "items": len(rows), "labels_allowed": list(LABELS)}
    return rows, manifest


def write_csv(path, rows: list[dict], columns: list[str]) -> None:
    """CSV with the CSV-injection guard on every cell (text comes from third-party websites)."""
    import csv

    from .store import csv_safe
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(columns)
        for r in rows:
            w.writerow([csv_safe(r.get(c, "")) for c in columns])


# ---------------------------------------------------------------- agreement + precision
class LabelError(ValueError):
    """A labelling sheet cannot be used (wrong items, unknown labels)."""


def read_labels(path) -> dict[str, str]:
    """item_id -> label ('' when the labeller left it blank). Unknown labels are an error, with the item named."""
    import csv
    out: dict[str, str] = {}
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames or not {"item_id", "label"} <= set(reader.fieldnames):
            raise LabelError(f"{path}: needs the columns item_id and label (use the sheet from `accessaudit sample`).")
        for row in reader:
            item, label = (row["item_id"] or "").strip(), (row["label"] or "").strip().lower()
            if not item:
                continue
            if label and label not in LABELS:
                raise LabelError(f"{path}: item {item} has label '{row['label']}'; allowed: {', '.join(LABELS)} or blank.")
            if item in out:
                raise LabelError(f"{path}: item {item} appears twice.")
            out[item] = label
    return out


def read_key(path) -> dict[str, dict]:
    import csv
    with open(path, newline="", encoding="utf-8") as fh:
        return {r["item_id"]: r for r in csv.DictReader(fh)}


def agreement(a: dict[str, str], b: dict[str, str], key: dict[str, dict],
              resolved: dict[str, str] | None = None, z: float = config.Z_95) -> dict:
    """Kappa (all labels and decisive-only), disagreements and per-rule precision."""
    if set(a) != set(b):
        only_a, only_b = sorted(set(a) - set(b)), sorted(set(b) - set(a))
        raise LabelError(f"The two sheets list different items (only in A: {only_a[:5]}, only in B: {only_b[:5]}). "
                         "Both must come from the same `accessaudit sample` run.")
    missing_key = sorted(set(a) - set(key))
    if missing_key:
        raise LabelError(f"Items not in key.csv: {missing_key[:5]}. Use the key.csv written next to the sheet.")
    ids = sorted(a, key=lambda i: (len(i), i))
    both = [i for i in ids if a[i] and b[i]]
    decisive = [i for i in both if a[i] in DECISIVE and b[i] in DECISIVE]
    la, lb = [a[i] for i in both], [b[i] for i in both]
    da, db_ = [a[i] for i in decisive], [b[i] for i in decisive]
    k_all, k_dec = cohen_kappa(la, lb), cohen_kappa(da, db_)
    result = {
        "items": len(ids), "labelled_by_both": len(both), "blank": len(ids) - len(both),
        "kappa_all_labels": {**_kappa_view(k_all), "ci95": kappa_bootstrap_ci(la, lb)},
        "kappa_decisive": {**_kappa_view(k_dec), "ci95": kappa_bootstrap_ci(da, db_),
                           "excluded_unsure": len(both) - len(decisive)},
        "disagreements": [{"item_id": i, "rule_id": key[i]["rule_id"], "label_a": a[i], "label_b": b[i]}
                          for i in both if a[i] != b[i]],
    }
    # Final label per item: the resolved file if given, otherwise only items where both agree decisively.
    if resolved is not None:
        final = {i: lab for i, lab in resolved.items() if lab in DECISIVE and i in key}
        result["precision_basis"] = "resolved labels"
    else:
        final = {i: a[i] for i in decisive if a[i] == b[i]}
        result["precision_basis"] = "items both labellers marked the same decisive label"
    counts: dict[tuple[str, str], list[int]] = {}
    for i, lab in final.items():
        c = counts.setdefault((key[i]["rule_id"], key[i]["outcome"]), [0, 0])
        c[0 if lab == "barrier" else 1] += 1
    result["precision"] = []
    for (rule, outcome), (tp, fp) in sorted(counts.items()):
        lo, hi = wilson_interval(tp, tp + fp, z)
        result["precision"].append({"rule_id": rule, "outcome": outcome, "confirmed": tp, "rejected": fp,
                                    "n": tp + fp, "precision": tp / (tp + fp), "ci95_low": lo, "ci95_high": hi})
    return result


def _kappa_view(k: dict) -> dict:
    out = {"n": k["n"], "observed_agreement": k["po"], "chance_agreement": k["pe"], "kappa": k["kappa"],
           "label": kappa_label(k["kappa"])}
    if "note" in k:
        out["note"] = k["note"]
    return out
