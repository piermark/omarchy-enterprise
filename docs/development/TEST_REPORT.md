# Test report

The starting regression suite ran 163 tests and passed. The development suite adds 13 focused tests, for 176 expected tests. Validation used the ordinary user, disposable test fixtures and the workspace exporter. Initial test runs used Python's default temporary directory and cleaned up their fixtures. The export and attempted workspace-only test fixtures stayed within the worktree.

| Check | Result |
| --- | --- |
| Baseline source checksums | 144 entries matched the imported source manifest. |
| Workspace regressions, default fixtures | 176 passed. |
| Workspace regressions, workspace-only TMPDIR | 176 ran with 3 failures and 27 errors. The sandbox presents a workspace ancestor as owned by an unrelated UID. The existing directory-safety checks reject it. |
| Python, shell, PKGBUILD and gettext | 86 Python sources and 11 shell sources passed syntax checks. The Italian catalog passed gettext validation. |
| Export integrity | 165 expected source paths matched the allowlist. Exported tree and archive verified against the regenerated manifest. Running the suite from the exported tree was blocked by the workspace-only fixture precondition. No application security checks were changed. |
| Package compatibility | Existing package version, dependencies, module install glob and signature verification preserved. Package build and installed smoke test were outside the phase. |
| Security and privacy | Changed-source checks and offline read-only/approval regressions passed. See [security and privacy review](SECURITY_PRIVACY_REVIEW.md) for the headless probe limitation. |
| Live rendering, directory, RDP, Windows and CUPS | Unexercised. Headless rendering blocked at isolation setup. |

Tests do not require real directory access, desktop accounts or network listeners. The existing suite's automated fallback check can report GTK4, Libadwaita or display unavailability. Interactive GTK rendering was outside the validated evidence.
