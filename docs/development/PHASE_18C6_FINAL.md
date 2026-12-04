# Phase 18C.6 · Native direct RDP

## Summary

Omarchy Enterprise now has an opt-in foreground launcher for one independent Hyprland session addressed directly by the Windows Remote Desktop client at an approved IPv4 address on TCP 13389. The desktop and protocol workers remain isolated. The direct Rust path configures the pinned IronRDP Hybrid and Hybrid-Ex modes and a one-time synthetic password. The ingress, launcher, certificate generation and offline desktop and input checks passed.

Current-source Rust integration is **BLOCKED** in this workspace. Bubblewrap refused the private network namespace preflight before Cargo ran, and this workspace has no GPU render node. The supervised direct trial is gated on a successful reference build. Windows negotiation, interactive operation and cleanup through mstsc are **NOT_TESTED**. No host listener was activated.

## Architecture and scope

The operator builds the three binaries, validates a specific endpoint and desktop configuration, prepares one-time credentials in a private directory and supplies an explicit authorization flag for foreground activation. The supervisor starts the existing graphics and protocol workers and waits for capture, input and protocol readiness. The host listener admits one socket from the approved source and closes before forwarding. Binary RDP traffic travels over private inherited descriptors to a private TCP loopback connection. IronRDP terminates TLS and runs CredSSP inside the protocol namespace. [Transport checkpoint](PHASE_18C6_TRANSPORT.md) · [Launcher checkpoint](PHASE_18C6_LAUNCHER.md)

The Rust worker validates CredSSP-delegated synthetic credentials before binding the private display and input. The first target is a 1280×720 US-layout fullscreen Foot terminal. Workspace, 1024×768, Italian and Polish profiles are available for separate trials. The one attachment ends on disconnect, stop or deadline and a new trial uses a fresh preparation. Capture and keyboard/pointer ownership stay with the private session. [Negotiation checkpoint](PHASE_18C6_MSTSC.md) · [Desktop checkpoint](PHASE_18C6_DESKTOP.md) · [Input checkpoint](PHASE_18C6_INPUT.md)

The admission window is 30 seconds and the attachment has 110 seconds. The source-IP restriction precedes TLS and account authentication. TLS key material stays private, and the cert's SAN is bound to the approved IP. The trial uses private namespaces and the existing render node qualification, with no redirection backends, persistent service, real user authentication, directory integration or changes to Windows policy. The existing isolated relay, synthetic qualification and Rollback Preview retain their previous behavior. [Security checkpoint](PHASE_18C6_SECURITY.md)

## Verification and blockers

- The current checkout and release export each passed 232 general Python cases. The native suite passed 122 cases, including 16 direct tests. Nine existing UNIX socketpair cases were blocked by EPERM and are reported separately.
- Three native C probes passed, along with three standalone Rust frame tests and all 12 Hyprland config combinations. TLS verification and exchange passed in an OpenSSL memory-BIO fixture. The direct launcher was exercised through validate, prepare, inspect and stop using the trusted private library and previous host output as ownership fixtures.
- Both source manifests and the private library checksum verified. Two release exports matched byte for byte with 196 expected entries, and the current socket tables showed zero lab listeners on 13389 and 3389.
- The current integrated build stopped at Bubblewrap's private-network `NETLINK_ROUTE` preflight. Four prior host builds succeeded, with 14 integrated Rust tests in the latest run. The revised Rust example, negotiation test and runtime path remain gated on a fresh reference build. [Quality checkpoint](PHASE_18C6_QUALITY.md)
- The expected workgroup mstsc workflow is direct TCP to the printed endpoint, peer certificate verification, synthetic CredSSP password authentication, RDP activation and the private desktop. The pinned server uses bare NTLM inside CredSSP. SPNEGO-wrapped authentication, a required trusted issuer unavailable in the lab, inability to verify the peer before sending the password, a Kerberos or Remote Credential Guard requirement, or an NTLM ban blocks this path. The pin also omits the Windows horizontal-wheel capability. [Negotiation checkpoint](PHASE_18C6_MSTSC.md) · [Input checkpoint](PHASE_18C6_INPUT.md) · [Windows procedure](RDP_NATIVE_FIRST_CONNECTION.md)

## Operator commands and cleanup

Run the following on the reference checkout to verify current source and build without activating the host listener.

```bash
export PATH="$HOME/oe-runs/rust-1.94.1.nA2BAYKM/rustup/toolchains/1.94.1-x86_64-unknown-linux-gnu/bin:$PATH"
test "$(git branch --show-current)" = development/0.6.0
sha256sum --check --quiet SOURCE-SHA256SUMS
(cd experiments/native-rdp && sha256sum --check --quiet SOURCE-SHA256SUMS)
sha256sum --check --quiet "$HOME/oe-runs/18B7-compact-20261130-163736/PRIVATE_LIBRARY.sha256"
oe_build=$(mktemp -d /tmp/oe-native-build.XXXXXXXX)
timeout -k 5s 1100s bash experiments/native-rdp/run.sh --build-desktop "$oe_build" </dev/null
```

After `DESKTOP_BUILD_STATUS=PASS`, complete the IP, credential and certificate steps in the [supervised runbook](RDP_NATIVE_FIRST_CONNECTION.md). Its verified `oe_direct` argument array contains the actual operator-approved inputs. Open `mstsc.exe /public` on Windows and use the exact endpoint reported by the foreground launcher. The Linux launch and cleanup commands are below.

```bash
python3 -IB experiments/native-rdp/direct.py validate "${oe_direct[@]}"
oe_session=$(mktemp -d /tmp/oe-native-session.XXXXXXXX)
python3 -IB experiments/native-rdp/direct.py prepare "$oe_session" "${oe_direct[@]}"
python3 -IB experiments/native-rdp/direct.py inspect "$oe_session"
```

In the supervised foreground terminal, activate the listener after the operators have confirmed the endpoint and fingerprint.

```bash
python3 -IB experiments/native-rdp/direct.py start "$oe_session" --authorize-direct-rdp
```

After the Windows disconnect, let the foreground supervisor exit. Ctrl+C requests an early stop. Verify process, listener and secret cleanup as defined in the runbook.

```bash
python3 -IB experiments/native-rdp/direct.py stop "$oe_session"
python3 -IB experiments/native-rdp/direct.py inspect "$oe_session"
oe_after=$(ss -H -ltn 'sport = :13389')
test -z "$oe_after"
for oe_file in token server.pem server.key.pem; do
  test ! -e "$oe_session/$oe_file"
done
```

## Changed files

- `experiments/native-rdp/direct.py`, `desktop.py` and `oe-lab.rs` implement the foreground launcher, private transport handoff and synthetic Hybrid security policy.
- `experiments/native-rdp/test_direct.py` and `experiments/native-rdp/SOURCE-SHA256SUMS` cover and verify the experimental sources. Unit tests in `oe-lab.rs` cover the updated credential policy and Hybrid offer selection.
- `docs/development/RDP_NATIVE_FIRST_CONNECTION.md`, `PHASE_18C6_FINAL.md` and the seven `PHASE_18C6_*.md` work-package checkpoints record the trial and evidence.

## Remaining production requirements

Qualify actual Windows negotiation, credential handling, desktop presentation, application input, idle stability and disconnect. Complete the production reviews of certificate trust and rotation, Kerberos and directory authorization, resource quotas and admission controls, sandbox and protocol attack surface, observability and deployment ownership. Retained reconnect, redirection, hardware encoding and additional capture profiles require separate qualification.

## Final statuses

| Status | Result |
| --- | --- |
| `NATIVE_DIRECT_TRANSPORT_STATUS` | **PASS_OFFLINE** · Mock admission and relay lifecycle. Host exposure **NOT_TESTED**. |
| `NATIVE_LAUNCHER_STATUS` | **PASS_OFFLINE** · Configuration, preparation, inspection, stop and foreground authorization gates. |
| `TLS_STATUS` | **PASS_OFFLINE** · Certificate checks and in-memory TLS fixture. Integrated server handshake **BLOCKED**. |
| `LAB_AUTHENTICATION_STATUS` | **BLOCKED** · Synthetic credential policy implemented. Current pinned Rust tests and full CredSSP exchange pending. |
| `MSTSC_NEGOTIATION_STATUS` | **BLOCKED** · A current-source integrated build is required before Windows negotiation can be checked. |
| `MSTSC_LIVE_ACCEPTANCE_STATUS` | **NOT_TESTED** · Supervised Windows operator only. |
| `HEADLESS_DESKTOP_STATUS` | **PASS_OFFLINE** for config and frame checks. Runtime **BLOCKED** here. |
| `KEYBOARD_STATUS` | **PASS_OFFLINE** for XKB and synthetic input probes. Windows delivery **NOT_TESTED**. |
| `MOUSE_STATUS` | **PASS_OFFLINE** for synthetic pointer probes. Windows motion, buttons and vertical scrolling **NOT_TESTED**. Windows horizontal scrolling **BLOCKED** by the pinned capabilities. |
| `SESSION_CLEANUP_STATUS` | **PASS_OFFLINE** for modeled, mocked and prepared-secret teardown. Live session teardown **NOT_TESTED**. |
| `INTEGRATED_BUILD_STATUS` | **BLOCKED** · Bubblewrap `NETLINK_ROUTE` EPERM. |
| `REGRESSION_TEST_STATUS` | **PASS_OFFLINE** · 232 general, 122 experimental, three C probes and three Rust frame tests. Nine experimental cases **BLOCKED**. |
| `SOURCE_INTEGRITY_STATUS` | **PASS_OFFLINE** · Both manifests, the trusted private library and release export parity verified. |
| `NEXT_OPERATOR_COMMAND` | From the reference checkout after the checks above, run `oe_build=$(mktemp -d /tmp/oe-native-build.XXXXXXXX) && timeout -k 5s 1100s bash experiments/native-rdp/run.sh --build-desktop "$oe_build" </dev/null`. |
