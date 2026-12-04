# 18C.4 checkpoint 07 · Quality and regression

| Check | Result |
| --- | --- |
| General Python regression | **PASS_OFFLINE** · 216 passed, 0 failures. Bounded by 110 seconds. |
| Experimental Python regression | **PASS_OFFLINE** · 95 passed, 0 failures. 104 cases discovered. **BLOCKED** · 9 individual cases required real UNIX socketpair I/O and received EPERM. Unittest reports two skip entries, including one class containing eight cases. Bounded by 110 seconds. |
| Native C build | **PASS_OFFLINE** · capture, FreeRDP client and input bridge compiled and linked with the installed dependencies and warnings as errors. The pre-existing FreeRDP deprecation warning switch remained enabled. |
| Native C self-tests | **PASS_OFFLINE** · 3 binaries passed. They cover frame conversion, output geometry, capture idle/error distinction, full-pixel and fragmented bitmap verification, linked WinPR diagnostics, and synthetic input and release. |
| Rust 1.94.1 standalone | **PASS_OFFLINE** · 2 frame-layout tests passed. The input adapter also compiled against a temporary fixture of the exact pinned public event declarations and passed 1 wire-format test. The fixture check does not exercise IronRDP's runtime or UNIX I/O. |
| Updated IronRDP example | **BLOCKED** · Full dependency build and integrated tests. Git retrieval could not resolve github.com and the private namespace preflight stopped before the build. |
| CLI and configuration | **PASS_OFFLINE** · Four changed Python files compiled and had no unresolved global references in a standard-library symbol-table scan. Three Bash build scripts and the acceptance shell blocks parsed. Hyprland and Foot accepted the lab configurations in config-only mode. Installed less lists mouse support. |
| Windows relay and desktop | **NOT_TESTED** · No PowerShell or mstsc execution. No current live capture, TLS, physical or virtual interactive input, or graphical acceptance. |
| Source integrity | **PASS_OFFLINE** · 193 public manifest entries, 25 native experiment entries, and all 194 Phase 15 release tree/archive entries verified. The export matched its existing allowlist and root manifest. Experiments and overnight notes stayed outside the export. |
| Existing worktree | **PASS_OFFLINE** · Compared 77 pre-existing modified or untracked file hashes. Only the nine declared native experiment files changed. Historical reports, Rollback Preview, the release allowlist and root manifest were preserved. |

The sandbox rejected Bubblewrap's network namespace setup when creating its `NETLINK_ROUTE` socket. The render node is absent, and UNIX socketpair sends returned EPERM. A local scratch-cleanup command was rejected by the tool's automatic review because it contained forced removal; the command did not run. The native and configuration-only checks used private temporary directories. The integrated acceptance commands are in [RDP_FIRST_CONNECTION.md](RDP_FIRST_CONNECTION.md).
