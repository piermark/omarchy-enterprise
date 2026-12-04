# Phase 18C.6 · Verification

| Check | Result and evidence |
| --- | --- |
| General Python | **PASS_OFFLINE** · 232 passed in the checkout and 232 in the exported source tree. |
| Experimental Python | **PASS_OFFLINE** · 122 passed, including 16 direct-mode cases. **BLOCKED** · Nine baseline cases require UNIX socketpair I/O and received EPERM on the initial discovery run. Unittest represented the eight-case class as one setup skip, plus one individual skip. The final bounded rerun excluded those nine cases and discovered 131 in total. |
| Native C | **PASS_OFFLINE** · Capture, FreeRDP client and input compiled and linked. The capture, client and input probes passed with strict warnings and the existing FreeRDP deprecation exception. FreeRDP and WinPR matched 3.32.2. |
| Hyprland configuration | **PASS_OFFLINE** · The installed Hyprland config validator passed all 12 combinations of profile, resolution and layout with a private temporary home and runtime. |
| Standalone Rust | **PASS_OFFLINE** · Three frame-profile tests passed with Rust 1.94.1. |
| Integrated pinned Rust | **BLOCKED** · The build entry point stopped at Bubblewrap's private network preflight with `NETLINK_ROUTE: Operation not permitted`. Cargo and dependency retrieval did not run. The modified example and its additional Hybrid negotiation test require a current-source reference build. |
| Direct launcher | **PASS_OFFLINE** · Executed the validate, prepare, inspect and stop CLI with documentation-only IPs, the verified private library and the previous host build as ownership fixtures. No binary from that previous build was executed in this check. |
| Direct connection and security fixtures | **PASS_OFFLINE** · Mocked exact bind, refused source, one attachment, readiness, bounded relay, partial writes, disconnect, cancellation and ownership. Real TLS verification and encrypted transfer used OpenSSL memory BIOs. |
| Runtime isolation and interoperability | **BLOCKED** · Current workspace lacks a render node and cannot create the private worker network namespace. **NOT_TESTED** · A host-network listener, mstsc negotiation, live CredSSP, session operation and Windows disconnect. |
| Integrity | **PASS_OFFLINE** · 195 root and 29 experimental source checksums, trusted private Aquamarine checksum, Aquamarine SONAME `libaquamarine.so.14` and Git whitespace checks. |
| Release export parity | **PASS_OFFLINE** · Two Phase 15 archives were byte-identical. All 196 tree and archive entries matched the existing allowlist plus checksum manifest, with byte and mode parity. Experimental RDP sources and Phase 18C.6 notes are outside the export. |
| Listener check | **PASS_OFFLINE** · Passive inspection of the current IPv4 and IPv6 TCP socket tables found zero listeners on 13389 or 3389. |

The supplied reference-host evidence reports four successful historical integrated builds. Its latest result reports 232 general, 115 experimental and 14 integrated Rust tests. Those numbers describe the pre-Phase-18C.6 source. The build remains the next reference-host gate before any live attempt.
