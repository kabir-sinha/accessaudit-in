# Privacy

How AccessAudit-IN keeps personal data and identifying details out of what it stores and publishes, and how that is
checked.

## Never collected
- No logins, no form submissions and no personal data from audited sites: the crawler loads public pages with GET
  requests only.
- No analytics, telemetry or tracking in the tool or its pages. The dashboard listens only on `127.0.0.1`.

## Never stored
- The contact shown to audited sites in the User-Agent: it is read from the environment at run time; a run records
  only that it was set, and a page that echoes it back has it replaced by `[contact]`.
- Device details: a run records the software versions it used, not the computer it ran on.

## Kept locally, never published
- Raw results databases, page snapshots and run folders (`out/`, `data/`): git-ignored, and a CI guard refuses any
  tracked database, data file or stray screenshot.
- Real site names and addresses, and the targets files that list them.
- The pseudonym key: held outside the repository and passed to the tool through the environment.

## Published
- Shareable reports, the analysis page and the files in `docs/results/` are pseudonymised by default: sites appear
  as keyed pseudonyms (HMAC-SHA256 with the pseudonym key), runs as keyed references, and no host, URL path, run id or
  local path is included. Naming sites requires an explicit option and produces a private output.
- The anonymised dataset export keeps only pseudonyms and page template roles (home, signup, login, contact,
  document); a test pins its columns.

## Checks
- `scripts/privacy_scan.py` scans every commit, every push and the pull request's title, body and branch name for
  secrets (keys, tokens, passwords, private keys, connection strings) and identifying details (e-mail addresses,
  phone and ID numbers, home-folder paths, device names, clock times, IP and MAC addresses, real domains, and names
  listed in a git-ignored terms file). Any hit blocks the change; hits are shown as category and line only, never the
  matched text.
- `accessaudit/release_scan.py` scans every release output (anonymised export, pseudonymised analysis) for place
  names, PIN codes, IP addresses, coordinates, e-mail addresses and the same personal terms; a hit blocks the release.
- Tests check that published outputs contain no run ids, site names or paths.

See also [`ETHICS.md`](ETHICS.md) (data handling and responsible disclosure) and [`../SECURITY.md`](../SECURITY.md).
