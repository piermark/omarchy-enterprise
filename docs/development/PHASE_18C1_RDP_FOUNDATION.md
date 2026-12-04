# Phase 18C.1 experimental RDP foundation

| Field | Status |
| --- | --- |
| `PHASE_18B_FINAL_STATUS` | **PASS_LIVE** — Authorized hardware-rendered 320 × 240 synthetic frame. The retained capture was independently checked against its SHA-256 and all 76,800 RGB pixels. [Phase 18B final report](PHASE_18B_FINAL_REPORT.md) |
| `RDP_ARCHITECTURE_SELECTION` | **SELECTED** — A thin IronRDP server adapter with a fixed laboratory display and a headless FreeRDP client. |
| `UPSTREAM_REVISION_STATUS` | **PINNED, SOURCE REVIEWED** — Both exact revisions, manifests, lockfiles and licenses were reviewed through the GitHub connector. The checkout and its lockfile and license blob IDs are checked before Cargo runs. |
| `LICENSE_COMPATIBILITY_STATUS` | **PRELIMINARY** — IronRDP is dual MIT/Apache-2.0, hypr-rdp is MIT, and FreeRDP is Apache-2.0. The first-party adapter and client use MIT. A transitive license audit is pending any binary distribution. |
| `RUST_TOOLCHAIN_STATUS` | **BLOCKED LOCALLY** — `rustc` and `cargo` were absent from PATH and no installed executables were found in the examined tool locations. The operator runner requires the upstream-pinned 1.94.1 toolchain. |
| `DEPENDENCY_STATUS` | **PINNED, RETRIEVAL BLOCKED LOCALLY** — Git reported `Could not resolve host: github.com`. A registry download probe reported `Could not resolve host: static.crates.io`. The exact dependency graph is pinned by the upstream lockfile. |
| `RDP_PROTOTYPE_STATUS` | **IMPLEMENTED** — Rust single-stream adapter, explicit opt-in launcher, and FreeRDP acceptance client. |
| `RDP_BUILD_STATUS` | **PARTIAL** — FreeRDP client compiled and linked against FreeRDP/WinPR 3.32.2 and OpenSSL 3.6.5. The Rust adapter and its Rust unit tests remain uncompiled. |
| `SYNTHETIC_FRAME_PROVIDER_STATUS` | **PASS_OFFLINE** — RGBW fixture, pixel format, payload validation, sequence checks, bounded replacement and queue shutdown exercised. |
| `WAYLAND_FRAME_PROVIDER_STATUS` | **PREPARED, DECODER TESTED OFFLINE** — Exact-frame handoff restricted to the generated OE-LAB fixture and pinned socket name. One-shot harness handoff to RDP and live streaming remain unqualified. |
| `TLS_STATUS` | **IMPLEMENTED, CERTIFICATE GENERATION TESTED OFFLINE** — An ephemeral leaf passed OpenSSL verification by IP and purpose. An alternate trust pin failed. FreeRDP callback and RDP TLS negotiation await the real protocol run. |
| `RDP_PROTOCOL_TEST_STATUS` | **PREPARED, LIVE RUN PENDING** — Requires the Rust build and a working private-loopback namespace. |
| `NETWORK_ISOLATION_STATUS` | **GUARDS TESTED OFFLINE, LIVE RUN BLOCKED LOCALLY** — Bubblewrap reported `loopback: Failed to create NETLINK_ROUTE socket: Operation not permitted`. The original Phase 18B no-network profile retains its live PASS. |
| `REGRESSION_TEST_STATUS` | **PASS_OFFLINE** — All 215 existing tests and 10 focused experimental Python tests passed. The input sink and identity predicate also have two Rust tests that await compilation. |
| `SOURCE_INTEGRITY_STATUS` | **PASS** — Reviewed source export and checkout manifests match. The experiment has a separate source manifest. The Phase 18B harness and Aquamarine experiment were preserved. |
| `NEXT_OPERATOR_COMMAND` | Run the SSH command below against the authorized lab checkout with the existing pinned toolchain and dependencies. |

## Upstream selection and exact pins

Phase 18A reviewed hypr-rdp v0.1.9 at `952870d42bd33d8da4b4a0497a36f18bb1e06f6b`. Its manifest and v4 lockfile pin IronRDP at `bc64e60220bf0479e91fa24e3d4e1e9521d84182`. hypr-rdp already has capture, encoding and input forwarding. A future isolated worker could use that functionality with separate compositor lifecycle management and a review of which channels and auth modes are enabled. Its default features include VA-API and incoming file clipboard support, and its dependency manifest includes PAM and Wayland integration. The reviewed worker runs in a compositor owner’s context. Enterprise session brokering and AD-compatible NLA remain separate engineering and interoperability work. [Phase 18A review](PHASE_18A_RDP_UPSTREAM_REVIEW.md) · [Pinned hypr-rdp manifest](https://github.com/MuNeNiCK/hypr-rdp/blob/952870d42bd33d8da4b4a0497a36f18bb1e06f6b/Cargo.toml) · [Pinned lockfile](https://github.com/MuNeNiCK/hypr-rdp/blob/952870d42bd33d8da4b4a0497a36f18bb1e06f6b/Cargo.lock) · [License](https://github.com/MuNeNiCK/hypr-rdp/blob/952870d42bd33d8da4b4a0497a36f18bb1e06f6b/LICENSE)

The initial prototype uses IronRDP’s existing negotiation, TLS, activation and bitmap encoding. `RdpServer::run_connection` takes one already-connected stream. The adapter uses the credential validator and connection binder to restrict the display to the fixed laboratory identity. Its display handler supplies one bitmap. No channel factories are installed for clipboard, drives, USB or audio. The compile command disables default features and enables only the TLS helper. [IronRDP server API](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs) · [Display API](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/display.rs) · [API documentation](https://docs.rs/ironrdp-server/)

The runner copies the first-party example into a disposable checkout of that IronRDP revision. Cargo uses the existing v4 lockfile without changing either manifest. That lockfile pins `ironrdp-server` 0.13.0, `tokio` 1.52.3, `tokio-rustls` 0.26.6, `rustls` 0.23.41, `bytes` 1.12.1 and `async-trait` 0.1.92. The build uses `--locked` and the Rust tests use `--frozen`. Cargo home and build output are private and disposable. The checkout retains both upstream license texts. The system FreeRDP 3.32.2 library is linked locally. Dependency source, binaries, runtime credentials, certificates and captures stay out of the release export. The export allowlist includes the two phase reports. [Pinned server manifest](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/Cargo.toml) · [Pinned IronRDP lockfile](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/Cargo.lock) · [MIT](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/LICENSE-MIT) · [Apache-2.0](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/LICENSE-APACHE) · [FreeRDP license](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/LICENSE)

## Experimental boundary

- The runner requires `--experimental-rdp`. It starts a new Bubblewrap network namespace and verifies distinct user, mount, PID, network, IPC and UTS namespaces, loopback as the only interface, absence of external routes and a capability-free worker. The dedicated listener uses `127.0.0.1:13389`, backlog one and a single accept per case. An accepted descriptor is passed to IronRDP. It never calls the IronRDP listener API.
- A private tmpfs holds a short-lived TLS key, the pinned certificate, the alternate certificate for the rejection case and one randomly generated synthetic token. FreeRDP checks the exact leaf, loopback IP SAN and validity interval through its verification callback. The sole admitted identity is `oe-lab` with empty domain and the per-run token in TLS-protected RDP ClientInfo. The binder checks identity and dimensions before exposing display and input handlers. This is laboratory authentication. Production authentication, PAM, NLA/AD and session brokering remain future milestones.
- The namespace exposes the worker executables, read-only runtime libraries, private procfs and synthetic devices. The qualification has wall-clock, CPU, address-space, file and descriptor limits. It closes the listener after each accept, reaps its children, verifies that TCP sockets have closed except kernel TIME_WAIT entries, removes scratch artifacts and exits the namespace. The build runner separately removes its private checkout and build output.
- The display handoff carries width, height, BGRX8888 format, stride, payload length and increasing sequence. The one-slot queue replaces an unread frame and reports backpressure as replacement. Shutdown clears the slot and wakes consumers. The Rust adapter consumes one bounded 320 × 240 frame and then waits for disconnect. The input sink counts up to 16 events and forwards none.
- The prepared Wayland helper invokes the unchanged Phase 18B harness for one capture of its generated OE-LAB output on its independent socket. It reads a bounded, private P6 capture and requires exact RGBW before returning a frame. It is outside the initial RDP launch path. A later streaming provider can feed this interface from in-process Wayland screencopy and damage notifications.

## Acceptance and next operator command

The first two real FreeRDP cases must reject a mismatched certificate pin and an incorrect laboratory identity before activation. The positive case checks the negotiated TLS protocol, certificate verification, session activation, negotiated desktop dimensions and all decoded RGB pixels in FreeRDP’s software framebuffer after a paint callback. It then disconnects. The runner reports `PASS_LIVE` only after both rejection cases pass, the positive case passes on both ends and namespace teardown completes.

From Bash, set `OE_LAB_SSH` and `OE_LAB_CHECKOUT` to the authorized SSH target and the remote development checkout containing this experiment. The runner retrieves and verifies the pinned IronRDP revision before acquiring its locked crates. Dependency acquisition is outside the runtime namespace so the qualification itself can run with only private loopback.

```bash
ssh "${OE_LAB_SSH:?Set the authorized lab SSH target}" \
    "bash -s -- $(printf '%q' "${OE_LAB_CHECKOUT:?Set the remote development checkout}")" <<'REMOTE'
set -eu
cd -- "$1"
sha256sum --check --quiet SOURCE-SHA256SUMS
git diff --check
python -B -m unittest discover -s experiments/native-rdp -v
bash experiments/native-rdp/run.sh --experimental-rdp
REMOTE
```
