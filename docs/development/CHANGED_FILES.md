# Changed files

| Paths | Change |
| --- | --- |
| `oe/rollback_preview.py`, `oe/control_center/operational.py`, `locale/it/LC_MESSAGES/omarchy-enterprise.po` | Native Recovery dialog, redacted state projections and Italian translations. |
| `oe/operational_cli.py` | Read-only trusted administrator projection, using existing authorization. |
| `oe/pilot_session.py`, `oe/bookmarks.py`, `oe/state.py` | Shared selective rollback target and bounded read support. |
| `oe/remote_session_model.py`, `oe/remote_graphics_model.py`, `oe/identity_design.py` | Synthetic lifecycle, graphics and identity validation. |
| `tests/test_community_cycle.py` | Offline model and rollback regression coverage. |
| `ROADMAP.md`, `docs/development/*.md` | Roadmap and development reports. |
| `packaging/phase15-source.txt`, `SOURCE-SHA256SUMS` | Development source allowlist and regenerated checksums. The published archive and signed artifacts were untouched. |

Package recipe, dependencies, package version, release metadata and signature verification code were preserved.
