# Phase 18C.1.1 RDP disconnect qualification

| Field | Status |
| --- | --- |
| `RDP_SERVER_BUILD_STATUS` | **PASS on the original live run. Updated build pending.** The existing private Rust and Cargo 1.94.1 binaries were verified. The pinned checkout and Cargo dependencies were absent, and GitHub DNS resolution failed in the sandbox. |
| `RDP_CLIENT_BUILD_STATUS` | **PASS.** The updated client compiled and linked locally with FreeRDP and WinPR 3.32.2 and OpenSSL 3.6.5 using the runner's warnings-as-errors flags. |
| `RDP_TLS_STATUS` | **PASS on the original live run. Updated run pending.** The client verified the pinned certificate and selected RDP TLS on the positive case. Mutual TLS shutdown has yet to be verified. |
| `RDP_NEGATIVE_AUTH_STATUS` | **PASS on the original live run. Updated run pending.** Both the wrong-pin and wrong-identity cases are mandatory and must fail before activation. |
| `RDP_FRAME_TRANSPORT_STATUS` | **PASS on the original live run. Updated run pending.** FreeRDP verified all 76,800 pixels of the 320 × 240 RGBW fixture. |
| `RDP_DISCONNECT_ROOT_CAUSE` | **Missing client-side RDP disconnect request established from source. Historical server error category unavailable.** The first harness discarded server stderr. |
| `RDP_DISCONNECT_FIX_STATUS` | **Implemented. Live confirmation pending.** The updated client requests protocol disconnect after frame verification. The server requires successful protocol completion, a completed bitmap write and local TLS transport shutdown. |
| `RDP_SERVER_EXIT_STATUS` | **Original positive case failed with client 0 and server 1.** The revised positive case requires both exit codes to be 0 and all required milestones to be present. |
| `RDP_CLEANUP_STATUS` | **Offline checks passed. Live cleanup pending.** Process reaping, socket state checks and private runtime artifact cleanup were exercised offline. Bubblewrap could not create its loopback route socket in the sandbox. |
| `REGRESSION_TEST_STATUS` | **215 of 215 Python regression tests and 18 of 18 experimental Python tests passed**, including all 10 existing experimental tests. The original live run passed both existing Rust tests. Both remain in the updated adapter, alongside four new lifecycle tests. Running the updated Rust suite requires the pinned dependencies. |
| `SOURCE_INTEGRITY_STATUS` | **PASS.** The checkout and experiment checksum manifests were verified. The release source allowlist includes this report and excludes the experimental sources and runtime artifacts. |
| `NEXT_OPERATOR_COMMAND` | Run the SSH command below on the authorized lab host using the existing private Rust toolchain. |

## Disconnect path

The original client called `freerdp_disconnect` after successful activation and exact framebuffer verification. FreeRDP 3.32.2 attempts the user-requested MCS Disconnect Provider Ultimatum only when the stored error is `FREERDP_ERROR_CONNECT_CANCELLED`. Its ordinary teardown frees the transport. The TLS BIO destructor attempts `SSL_shutdown` under its shutdown and initialization conditions and discards the result. The original client success marker therefore established local teardown and exact frame reception, with server-side RDP disconnect still unobserved. [FreeRDP disconnect implementation](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/libfreerdp/core/freerdp.c#L611-L665), [transport teardown](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/libfreerdp/core/transport.c#L1662-L1687), [TLS BIO destructor](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/libfreerdp/crypto/tls.c#L617-L645)

At IronRDP revision `bc64e60220bf0479e91fa24e3d4e1e9521d84182`, a `UserRequested` ultimatum ends the active loop on its disconnect path. IronRDP reunites the framed halves and attempts TLS shutdown after successful protocol completion. A zero-length read before a complete PDU is an `UnexpectedEof` from the framer. The active loop propagates read and dispatch errors, so a transport close alone can fail even after frame delivery. rustls can also raise `UnexpectedEof` when TCP closes before a TLS `close_notify`. The historical diagnostics establish neither EOF variant, a reset nor a deadline as the specific error. The display's pending future keeps the session open after the bitmap and is cancelled when another loop branch finishes. The original outer timeout already propagated failure, including when the loop did not finish within nine seconds. [Pinned IronRDP server](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L4659-L5028), [MCS dispatch](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L5653-L5657), [TLS finalization](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L3042-L3068), [framed reads](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-async/src/framed.rs#L125-L174), [rustls EOF handling](https://github.com/rustls/rustls/blob/v/0.23.41/rustls/src/conn.rs#L181-L198)

After a successful framebuffer check, the updated client uses `freerdp_abort_connect_context` to request user disconnect and then calls `freerdp_disconnect`. IronRDP must independently reach the active display provider and finish its bitmap writes. The next poll for a display update marks the completed write because the pinned dispatcher requests another update only after writing all fragments. The provider continues waiting for the protocol loop. The adapter also observes successful TCP write-half shutdown after tokio-rustls flushes the local TLS `close_notify`, because IronRDP logs and discards errors from that last shutdown call. This observation covers the local shutdown only. The server still exits nonzero for incoming EOF, a transport or protocol error, an incomplete connection or a deadline. [FreeRDP cancellation API](https://github.com/FreeRDP/FreeRDP/blob/3.32.2/libfreerdp/core/freerdp.c#L328-L335), [pinned display dispatcher](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L4754-L4785), [tokio-rustls shutdown](https://github.com/rustls/tokio-rustls/blob/v/0.26.6/src/common/mod.rs#L361-L375)

## Bounded diagnostics and cleanup

Each case captures both stderr streams in anonymous files inside the private runtime tmpfs under the existing file-size limit. The launcher reads up to 4 KiB per peer before closing the files. Only complete, allowlisted records are emitted. They cover negotiation, TLS and pin status, laboratory identity, activation, frame write and verification, disconnect, server error category, both exit codes and cleanup. The error categories distinguish IronRDP framing EOF, rustls truncation, a reset, and bounded timeout. The filters omit raw error text, credentials, certificate material, packet data and paths. The positive case requires independent client and server evidence as well as a clean two-process exit.

The Rust connection has a nine-second deadline. The launcher shares a 12-second case deadline across the peer waits and waits at most three seconds for server exit after client completion. On any case result it attempts to reap both children and checks the private TCP and UDP tables. TCP TIME_WAIT may remain until namespace teardown. Runtime artifacts are removed on failure as well as success. Namespace teardown and both negative cases must pass before the launcher emits full live qualification.

## Operator command

Set `OE_LAB_SSH` to the authorized SSH target, `OE_LAB_CHECKOUT` to the remote checkout containing the revised experiment, and `OE_LAB_RUST_ROOT` to the existing private toolchain directory on that host. The runner verifies the pinned revision and lockfile, uses a disposable Cargo home and checks namespace creation before building.

```bash
ssh "${OE_LAB_SSH:?Set the authorized lab SSH target}" \
    "bash -s -- $(printf '%q ' "${OE_LAB_CHECKOUT:?Set the remote checkout}" \
                            "${OE_LAB_RUST_ROOT:?Set the existing remote toolchain root}")" <<'REMOTE'
set -eu
cd -- "$1"
toolchain_bins=("$2"/rustup/toolchains/1.94.1-*/bin)
test "${#toolchain_bins[@]}" -eq 1
test -x "${toolchain_bins[0]}/rustc"
test -x "${toolchain_bins[0]}/cargo"
export PATH="${toolchain_bins[0]}:$PATH"
sha256sum --check --quiet SOURCE-SHA256SUMS
bash experiments/native-rdp/run.sh --experimental-rdp
REMOTE
```
