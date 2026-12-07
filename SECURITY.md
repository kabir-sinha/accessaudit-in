# Security policy

## Reporting a vulnerability
Please report security issues privately to the repository owner through GitHub. Do not open a public issue, pull
request or discussion for a security problem.

Useful details: what is affected (file, command or page), how to reproduce it, and what an attacker could do with it.
Reports are acknowledged and handled privately; the fix is described in `CHANGELOG.md` once it is released.

## Scope
- The audit engine, the command-line tool, the local dashboard and the generated reports in this repository.
- The privacy of published outputs: anything that could identify an audited site in a pseudonymised file, or
  personal data in the repository.

Out of scope: the websites audited in the study (report those to their owners) and third-party packages (report
those upstream; this repository updates them through Dependabot).

## Supported versions
Only the latest commit on `main` is supported.
