# NEXUS v2.3.0 — Release validation

Validation date: 2026-12-20. Environment: Linux, CPython 3.14.10, SQLite 3.55.0 and Node.js 26.15.0.

## Automated verification

| Check | Result |
| --- | --- |
| Python unittest discovery | 82 passed in 21.400 seconds, zero failures or skips |
| API, authentication, revocation, security, project isolation, artifacts, ZIP and migration | Covered by the Python suite using the production HTTP handler and controlled provider responses |
| Python SDK | Passed against the production HTTP handler through in-memory transport, included in the 82 tests |
| JavaScript SDK | Passed standalone request, response, SSE and error-handling assertions using controlled fetch responses |
| DOM interface | Passed with the real application and production HTTP handler in JSDOM |
| axe-core | Passed selected accessibility rules in the DOM suite |
| Chromium browser | Blocked at launch by restricted socket operations in the local environment |
| Integrity | Doctor passed SQLite quick check, vault round trip and static asset checks using temporary data; loopback binding was blocked |
| Syntax and JSON | JavaScript application and SDK syntax, cURL shell syntax and documentation JSON parsing passed |
| Dependency versions | All three installed runtime packages matched requirements.txt |
| Vulnerability audit | pip-audit is unavailable locally and registry access is restricted; CI is configured to run dependency and secret audits |
| Live provider inference | Not executed; no paid provider credits were consumed |

The system Python's global package consistency check reported unrelated installed-package conflicts involving python-dateutil and curl-adapter. The project CI installs requirements into a clean runner.

### Test count reconciliation

| Python module | Discovered methods |
| --- | ---: |
| test_nexus | 28 |
| test_cost_policy | 13 |
| test_adaptive | 11 |
| test_finance_data | 9 |
| test_core | 8 |
| test_policy_finalization | 6 |
| test_stable_release | 6 |
| test_sdk | 1 |
| Total | 82 |

Before the SDK test was added, the same discovery command passed 81 tests. The stable-release suite groups 20 numbered acceptance scenarios in six test methods. The grouping covers initialization and migration (1–2), provider and decision engine (3–4), artifact and export incident (5–9), quotas and checkpoint recovery (10–11), authentication, API, artifacts, isolation and finance (12–19), and restart (20). The scenario count is a coverage description, whereas unittest reports executed methods. Historical 45- and 56-test reports refer to earlier releases. The JavaScript checks and DOM suite are reported separately.

## Publication audit

The accessible historical recovery repository contained three commits, 89 blobs and 21 trees. Git object integrity passed. A local pattern scan inspected the source tree, historical blobs and commit objects, source archives and generated ZIP contents for common provider token formats, NEXUS keys, PEM private keys and literal credential assignments. No actual credentials were identified in the source and historical objects by these checks. A synthetic invalid URL in tests uses the reserved example.com domain.

Local recovery keys, encrypted backups, generated evidence and machine-specific documentation details were identified as private material. Original reports and private recovery material remain local. The public candidate uses a fresh Git history of reviewed files; historical commit metadata and runtime files are excluded. Encrypted backups were classified as private by type and excluded without decrypting them. Pattern scanning cannot establish the absence of arbitrary secrets. CI includes Gitleaks for an independent history scan.

## License review

The installed cryptography 51.0.1 package declares Apache-2.0 OR BSD-3-Clause, cffi 2.1.1 declares MIT-0, and pycparser 3.12 declares BSD-3-Clause. These permissive runtime licenses are compatible with distribution of independently authored NEXUS code under Apache-2.0, with applicable third-party notices retained. The source review records external projects as architectural references. The owner confirmed the rights and authorized distribution of NEXUS under Apache-2.0.

References: [Apache License](https://www.apache.org/licenses/LICENSE-2.0.html), [cryptography](https://cryptography.io/en/38.0.4/changelog/), [cffi](https://github.com/python-cffi/cffi/blob/main/LICENSE), [pycparser](https://github.com/eliben/pycparser).

The owner approved public distribution.

## GitHub publication and verification

The v2.3.0 release was published on December 20, 2026. The release tag resolves to commit `6d31d7099ff3cc67a39339304894c4d99604d173`, whose Git tree exactly matched the audited local snapshot of 86 files. The release workflow completed successfully. See the [official release](https://github.com/OtavioHG/Nexus_Core/releases/tag/v2.3.0) and [publication workflow](https://github.com/OtavioHG/Nexus_Core/actions/runs/50687392536).

The [fourth public CI run](https://github.com/OtavioHG/Nexus_Core/actions/runs/50687887881), against commit `4ec0bae8582c0fcd2b46bb741f8a1c4b0badfb56`, passed every job:

| Check | GitHub Actions result |
| --- | --- |
| Python 3.11 | 82 tests passed in 19.421 seconds |
| Python 3.14 | 82 tests passed in 14.788 seconds |
| Integrity and dependency consistency | SQLite, vault and loopback passed on both Python versions; no broken requirements |
| Python dependency audit | No known vulnerabilities reported by pip-audit on both versions |
| JavaScript dependency audit | Zero vulnerabilities reported by npm audit |
| JavaScript SDK | Passed |
| JSDOM and axe-core | Passed |
| Chromium | Passed the browser flow and mobile navigation |
| Gitleaks | Five public commits scanned; no leaks found following review of two exact synthetic matches |

The initial CI scan flagged a fixture key and an example UI authorization placeholder. Both were verified against source. Only their exact historical fingerprints are documented in `.gitleaksignore`; the full public history is scanned on each CI run. The Chromium test harness was adjusted to use a controlled loopback server and standard headless Chromium. These follow-up commits change only the test infrastructure and retain the original release tag and runtime code.

Live inference against external providers remains untested; no paid inference was performed.
