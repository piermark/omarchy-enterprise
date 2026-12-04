# Phase 18C.6.3 capture and connection reliability

The reference host reached the isolated Hyprland desktop, mapped Foot, initialized capture and input, and accepted the authorized TCP connection on port 13389. Windows reported a timeout. No authentication decision, RDP activation or first desktop frame was observed. The exact initiating cause of that attempt remains undetermined. Successful mstsc acceptance is **PENDING**.

## Confirmed defects and evidence

- Desktop capture used to exit after 45 seconds without its first encoder credit and after five seconds between subsequent credits. The server first requests a frame from the post-activation display loop. The admission window alone can consume 30 seconds, and protocol negotiation and activation continue after admission. After activation a slow encoder or network write can also delay the next credit. The capture timeout could therefore terminate the graphics worker during otherwise valid protocol setup or flow control. The synthetic C test exercises more than 45 initial and more than five subsequent one-second poll intervals without wall-clock delay.
- The pinned IronRDP display loop retries `Err` from `next_update()`. Desktop capture EOF and invalid or partial frame exchanges previously returned `Err` even though the stream could no longer recover. The adapter now returns `Ok(None)` and records a capture failure for the final connection result. A completed TLS shutdown and a previously written frame cannot turn that failure into a successful session. [Pinned display dispatch loop](https://raw.githubusercontent.com/Devolutions/IronRDP/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L4501)
- The direct supervisor treated a nonzero protocol worker exit as an immediate relay failure. The child can exit while its final output is still queued in the socket. The relay now drains protocol output to EOF before evaluating that exit. It also drains readable output when the peer has stopped accepting input. In the stdio entry point, process diagnostics go to stderr so they stay out of the byte stream.
- The old capture message covered multiple failures and a handled `SIGTERM`. A pre-activation capture failure could make the graphics supervisor fail and cause the direct relay to close the protocol transport. Conversely, an incomplete protocol connection releases the capture and input channels during teardown. The old exit lines were emitted during reaping and omit the time and reason that triggered cleanup. Foot documents 230 as an application failure exit code. The reference report gives no evidence that identifies its cause, ties it to a resource limit, or establishes that it preceded connection teardown. [Foot exit status](https://manpages.debian.org/testing/foot/foot.1.en.html#EXIT_STATUS)
- The old `TLS_HANDSHAKE_STATUS=SERVER_ESTABLISHED` came from the credential validator. A missing marker only shows that the callback was unobserved. The pinned managed TLS path can return successfully from the server API when TLS accept ends early, and the adapter then reports an incomplete connection. The API also drives CredSSP before RDP finalization. The new stage reports the last application observation and leaves the exact pre-authentication failure to correlated evidence. [Pinned TLS accept](https://raw.githubusercontent.com/Devolutions/IronRDP/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L1535) · [Pinned CredSSP call](https://raw.githubusercontent.com/Devolutions/IronRDP/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L1742) · [Pinned connection return](https://raw.githubusercontent.com/Devolutions/IronRDP/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L2802)

The live record leaves certificate handling, early transport closure, TLS, CredSSP and later RDP setup as subjects for the next trial. The pinned Linux adapter uses bare NTLM within CredSSP with the configured synthetic workgroup identity and delegated password. A Windows client that requires Kerberos, Remote Credential Guard or another unsupported mechanism, or whose policy disallows the laboratory NTLM exchange, is blocked at this pin. The certificate gate also blocks a trial if the operator cannot verify the approved peer before supplying the password. Record either case against the existing Windows policy. [Pinned client compatibility notes](PHASE_18C6_MSTSC.md) · [Microsoft CredSSP sequencing](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-cssp/385a7489-d46b-464c-b224-f7340e308a5c)

## Startup, flow control and shutdown

| Checkpoint | Meaning |
| --- | --- |
| Compositor and application | The launcher checks the private renderer and the single `OE-LAB` monitor. Foot must map at the required geometry. The workspace profile also requires its bar, which remains the required application once the workspace is active. |
| Capture initialization and readiness | Output identity, Wayland capture protocols, SHM constraints and allocation precede `INITIALIZED`. The first complete Wayland snapshot precedes `FIRST_SNAPSHOT` and the private `P` byte. Capture keeps that snapshot until its first `R` credit. |
| Input readiness | Input sends its `P` byte after configuring and synchronizing the private Wayland virtual devices and keymap. The supervisor consumes both endpoint readiness bytes before starting the private protocol worker. |
| Protocol configuration and admission | Rust validates the inherited descriptors and prepares its TLS identity and CredSSP configuration. Python consumes Rust's setup byte on a separate socketpair. The outer supervisor consumes its own readiness byte before opening the host listener. The listener closes after the single approved source attaches. |
| Authentication, binding and activation | The validator records when it reaches a decision. The binder transfers the session-owned capture and input descriptors only for the authorized identity and correct display size. The pinned server calls the display provider after RDP activation. The lifecycle records distinguish these milestones. [Pinned binder and capability exchange](https://raw.githubusercontent.com/Devolutions/IronRDP/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L5859) · [Pinned display startup](https://raw.githubusercontent.com/Devolutions/IronRDP/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-server/src/server.rs#L4434) |
| Capture flow | The encoder requests one update at a time. Capture returns a validated snapshot or the existing idle reply when the desktop has no new commit. The producer waits through idle credit polls under the existing supervised session lifetime. Per-frame transfer budgets and capture pacing apply once credit arrives. |
| Channel shutdown | After the Rust child is reaped, the protocol worker explicitly closes both directions of the capture channel to interrupt a frame being published. It closes the write direction of input so queued input can drain and the bridge can release held keys. Explicit shutdown reaches endpoints even when a namespace parent inherited a duplicate descriptor. A clean capture EOF means the consumer channel closed and can follow an incomplete protocol connection. |
| Reaping and session result | Graphics reaps input and capture before applications and compositor and verifies Wayland shutdown. The supervisor removes scratch and the one-time secrets. A successful direct session requires the first server frame, a successful server-side TLS shutdown and clean protocol and graphics worker exits. The Windows operator independently verifies what the client displayed. |

The 35-second graphics readiness gate, five-second protocol setup gate, 30-second admission window, 110-second direct attachment limit and 150-second server connection deadline still apply. The private graphics worker retains its 20-second CPU budget and 4 MiB file limit, subject to tighter inherited limits. TLS and NLA requirements, the peer certificate gate, source filtering, one-time credentials and the one-connection policy apply throughout the trial. TCP 13389 is the laboratory port. TCP 3389 is the production port.

## Diagnostic records

Elapsed values are monotonic milliseconds from the start of the corresponding worker, readiness wait, relay or connection. Use the UTC trial window to correlate the Linux and Windows reports. Asynchronous worker cleanup lines can interleave.

| Record | Meaning |
| --- | --- |
| `desktop_application_readiness` JSON | `READY`, `TIMEOUT`, `UNEXPECTED_EXIT` or `CHECK_FAILED` names the application and reports elapsed time. |
| `DESKTOP_CAPTURE=INITIALIZED,<ms>`, `FIRST_SNAPSHOT,<ms>`, `FIRST_CREDIT,<ms>` | Local capture setup, first successful snapshot and first encoder request. |
| `DESKTOP_CAPTURE_EXIT=<category>,<ms>` | `CHANNEL_CLOSED`, `CANCELLED`, `INITIALIZATION_FAILED`, `SNAPSHOT_FAILED`, `READINESS_WRITE_FAILED`, `INVALID_CREDIT`, `CHANNEL_IO_FAILED`, `CHANNEL_WRITE_TIMEOUT` or `PACING_FAILED`. |
| `DESKTOP_READINESS=<worker>,<category>,<ms>` | `READY`, `CHANNEL_CLOSED`, `INVALID_MARKER`, `TIMEOUT` or `UNEXPECTED_WORKER_EXIT`. The runtime graphics monitor also reports the name of an unexpectedly exited application or endpoint. |
| `DESKTOP_PROTOCOL=CONFIGURED,<ms>`, `DIRECT_PROTOCOL=CONFIGURED_FOR_TLS_AND_CREDSSP`, `DIRECT_TRANSPORT=ACCEPTED,<ms>` | Local setup and transport admission. |
| `AUTHENTICATION_STATUS=DECISION_REACHED`, `LAB_IDENTITY_STATUS=ACCEPTED`, `DESKTOP_SESSION=BOUND`, `RDP_ACTIVATION_STATUS=SERVER_ACTIVE`, `DESKTOP_FIRST_FRAME=SERVER_WRITTEN` | Validator reached, accepted binding, activation and the server's first frame write. A rejection can emit `LAB_IDENTITY_STATUS=REJECTED` or `CREDSSP_REQUIRED`. |
| `DESKTOP_PROTOCOL_EXIT=<outcome>,<stage>,<category>,<ms>` | `INCOMPLETE`, `TIMEOUT`, `TERMINATED` or `NORMAL_SHUTDOWN`, with the last observed stage. `BEFORE_AUTHENTICATION_DECISION` can include a TLS or CredSSP failure. `DESKTOP_CAPTURE_FAILURE` identifies a failed encoder exchange by its fixed category, operation and detail. |
| `DESKTOP_RELAY=<leg>,<category>,<ms>`, `DESKTOP_PROTOCOL_CHANNELS=SHUTDOWN_REQUESTED` | EOF, output drained, a peer that stopped reading, relay timeout and the endpoint shutdown request. |
| `desktop_*_exit` JSON and `DESKTOP_APP_DIAGNOSTIC` | Fixed exit code, signal, cleanup action and elapsed time. Application stderr is drained and discarded. Its diagnostic count is capped at 16 KiB per application. |
| `DIRECT_WORKERS=REAPED`, `DIRECT_SECRETS=REMOVED`, `DIRECT_STATE=<state>` | Worker, secret and final session evidence after success or failure. |

The records exclude credentials, authentication messages, network payloads and desktop contents. Correlate a capture failure with `DESKTOP_GRAPHICS_LIFECYCLE`, `DESKTOP_PROTOCOL_CHANNELS` and `DESKTOP_PROTOCOL_EXIT` to see which worker reported a failure and which channel closures occurred during cleanup.

## Verification

| Check | Result |
| --- | --- |
| General Python | **PASS_OFFLINE** · 235 passed. Added delayed mapping, application timeout and unexpected exit cases. |
| Native RDP Python | **PASS_OFFLINE** · 131 passed. **BLOCKED** · Nine real Unix socketpair cases received `EPERM`. Unittest reports 132 tests and two skip entries, including the setup skip for the eight-case class. New synthetic coverage includes readiness and EOF, worker exit, pending relay output, cleanup ordering and diagnostic privacy. |
| C builds and tests | **PASS_OFFLINE** · Capture and its credit/EOF test, input and its self-test, FreeRDP client and its self-test, and render-node fixture compilation and linking. |
| Rust | **PASS_OFFLINE** · Three standalone frame module tests. **BLOCKED** · The official integrated build stopped at Bubblewrap's private network preflight with `NETLINK_ROUTE: Operation not permitted`. No current-source integrated server or Rust example tests were produced by that attempt. The new example tests cover pre-activation termination and capture EOF after a first frame. |
| Static and source integrity | **PASS_OFFLINE** · 94 Python sources compiled, indentation and applicable Bash syntax checks passed, and both SHA-256 manifests verified with 195 release entries and 29 native RDP entries. |
| Live acceptance | **PENDING** · This workspace exposes no render node and no live listener or mstsc test was run. The reference host's verified startup and TCP admission predate these changes. |

## Next supervised attempt

Rebuild the integrated bundle on the approved reference host using the pinned toolchain already present there. Both `capture` and `server` changed. The build stages all three executables, including `input`, and the launcher stages the current Python. Reuse the checksum-verified private Aquamarine library. Use Step 1 of the runbook to verify the checkout, source and library before building. [First supervised native RDP connection](RDP_NATIVE_FIRST_CONNECTION.md)

```bash
set -euo pipefail
umask 077
export PATH="$HOME/oe-runs/rust-1.94.1.nA2BAYKM/rustup/toolchains/1.94.1-x86_64-unknown-linux-gnu/bin:$PATH"
oe_build=$(mktemp -d /tmp/oe-native-build.XXXXXXXX)
timeout -k 5s 1100s bash experiments/native-rdp/run.sh --build-desktop "$oe_build" </dev/null
```

Populate `oe_direct` with this `oe_build` and the approved endpoints in Step 2, then create a fresh session. Complete the Step 3 certificate checks before the foreground start.

```bash
oe_session=$(mktemp -d /tmp/oe-native-session.XXXXXXXX)
printf 'DIRECT_SESSION_DIRECTORY=%s\n' "$oe_session"
python3 -IB experiments/native-rdp/direct.py prepare "$oe_session" "${oe_direct[@]}"
python3 -IB experiments/native-rdp/direct.py inspect "$oe_session"
```

```bash
date -u +%FT%TZ
python3 -IB experiments/native-rdp/direct.py start "$oe_session" --authorize-direct-rdp
```

Attempt one mstsc connection after `DIRECT_LISTENER=OPEN`. Record the Windows build, mstsc version, UTC trial window, error and extended error codes, last visible step, and bounded event IDs and timestamps from the existing RDP client Operational and Schannel logs. The runbook gives the read-only PowerShell commands and the post-trial listener, scratch and secret checks. [Windows diagnostics](RDP_NATIVE_FIRST_CONNECTION.md#windows-diagnostic-records) · [Cleanup verification](RDP_NATIVE_FIRST_CONNECTION.md#7-stop-and-verify-cleanup)
