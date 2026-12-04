# Phase 19 supervised Windows acceptance

Use the approved Omarchy reference host, Windows client and unprivileged
operator terminal. The candidate dependency remains unqualified. A retained
pin can serve the currently documented bare-NTLM laboratory path if client
policy allows it. A client requiring SPNEGO-wrapped NTLM is **BLOCKED** at
that pin. The supervised wrapper requires a fresh default-pin build for the
current checkout. The preserved Phase 19 reference build documents an earlier
source digest. [Reference evidence and candidate command](PHASE_19J_FINAL_REPORT.md)

## Reference build and verification

Put the existing Rust and Cargo 1.94.1 binaries on PATH, then run from the
development checkout.

```bash
tools/rdp-engineering.sh --mode reference --full
```

Record the printed private run directory, successful preflight, offline tests,
and `build PASS_BUILD`. The command invokes the official namespace preflight,
pinned locked Rust build and frozen integrated tests. A namespace denial stops
the build. Correct ordinary prerequisites only through their approved host
workflow. Start a new run after source changes. Use `--status`, `--report` or
`--resume` with the existing `--run-dir` to review or resume an interrupted run.
A stale or modified artifact is rejected.

## Certificate readiness

The authorized PKI administrator should supply a short-lived server leaf
with a DNS SAN for the approved fully qualified name or an IP SAN matching
the approved bind IPv4, plus `CA:FALSE`, `digitalSignature`, and the TLS
`serverAuth` extended key usage. Deliver the server PEM chain with the leaf
first and intermediates in issuer order, the matching unencrypted PKCS#8 PEM
key, and a separate PEM bundle of trust anchors already accepted by the
Windows client. Place the three inputs in private owner-only files with modes
`0400` or `0600`. Keep the private key in the administrator's authorized
handoff channel and outside the checkout.

```bash
tools/rdp-engineering.sh --certificate-readiness \
  --bind-ip "$oe_bind" --certificate-name "$oe_endpoint" \
  --trusted-tls "$oe_chain" "$oe_key" "$oe_ca"
```

Require `certificate-readiness PASS_OFFLINE`. Use `--report --run-dir`
with the printed directory to read the leaf SHA-256. The check verifies the
matching key, explicit chain trust, SAN and server certificate properties
without opening a listener or creating a lab credential. The supervised
command repeats the material checks at preparation and start. Verify name
resolution, revocation as required by Windows policy, and trust in mstsc
before credential delegation. If any gate is unavailable, record **BLOCKED**.

## Supervised trial

Before starting, confirm the approved source IPv4, bind IPv4, client computer
name, exact IP or DNS identity, any address translation and the client's ability
to verify the peer before credential delegation. Obtain the already trusted
lab CA bundle, leaf chain and matching PKCS#8 private key through the authorized
provisioning path. The chain begins with the server leaf. Confirm DNS resolves
to the approved endpoint if testing DNS. Verify the approved private Aquamarine
library and its existing SHA-256. There must be a supervisor at each endpoint.

Set `oe_run` to the passing current-source default-pin reference run. Set
`oe_bind` and `oe_client` to the approved bind and source IPv4 addresses,
`oe_computer` to the Windows computer name, and `oe_endpoint` to the
validated certificate identity. Set `oe_chain`, `oe_key`, `oe_ca` and
`oe_aquamarine` to absolute local file paths, and `oe_library_sha256` to the
approved library digest. Keep the terminal unrecorded.

```bash
tools/rdp-engineering.sh --mode supervised --supervised-trial --run-dir "$oe_run" \
  --bind-ip "$oe_bind" --client-ip "$oe_client" --credential-domain "$oe_computer" \
  --certificate-name "$oe_endpoint" --trusted-tls "$oe_chain" "$oe_key" "$oe_ca" \
  --private-library "$oe_aquamarine" --library-sha256 "$oe_library_sha256"
```

The command verifies source and artifacts, checks TCP 13389 without making a
connection, creates a fresh session and prints the expected fingerprint. In
mstsc open `mstsc.exe /public`, choose a single display and switch off clipboard,
printer, drive and other device redirection. Confirm there is no gateway or
automatic/saved credential use. If either endpoint is unready, press Enter to
cancel and the prepared credentials will be removed. When both operators are
ready, type `START` to explicitly authorize the one-shot listener. Wait for
`DIRECT_LISTENER=OPEN` before connecting. A TCP test to the active lab port
would consume the one authorized attachment.

Use the Windows UI with the printed name/IP and port. Compare the certificate
on that same connection to the expected fingerprint under existing Windows
policy. If mstsc requests credentials before the operator can verify the peer,
or requires a warning override, cancel and record **BLOCKED**. Once verified,
read the token from the printed session directory in a separate unrecorded
operator terminal and provide it through the approved private channel. The
credential format is `COMPUTERNAME\oe-lab`.

```bash
cat "$oe_session/token" >/dev/tty
printf '\n' >/dev/tty
```

Record the Windows build, mstsc version, UTC trial interval, phase reached and
redacted status categories. Keep credentials, raw authentication messages,
network payloads and private logs out of the worksheet. Correlate Windows
errors only with the same TCP admission. Keep later retry timeouts separate.

| Gate | Required evidence |
| --- | --- |
| Certificate | Exact endpoint and leaf fingerprint verified by mstsc before synthetic credential delegation. |
| TCP | `DIRECT_ADMISSION=SOURCE_APPROVED` and `DIRECT_TRANSPORT=ACCEPTED` for one attempt. |
| Security negotiation | Client uses peer-verified TLS and NLA. Record opaque early termination at the last observable stage. |
| Authentication | `AUTHENTICATION_STATUS=DECISION_REACHED` and `LAB_IDENTITY_STATUS=ACCEPTED`. |
| Session binding | `DESKTOP_SESSION=BOUND` and the isolated Foot prompt from the intended desktop. |
| RDP activation | `RDP_ACTIVATION_STATUS=SERVER_ACTIVE`. |
| First server frame | `DESKTOP_FIRST_FRAME=SERVER_WRITTEN`. |
| First visible frame | The Windows operator sees the private `oe-lab$` desktop in mstsc. |
| Keyboard | Type a synthetic command, check modifiers and key release, then record the configured layout. Repeat Italian and Polish in separate approved preparations after the baseline. |
| Pointer | Verify move, click, selection and vertical scrolling with synthetic content. Record horizontal wheel **BLOCKED** at the current pin. |
| Idle stability | After 60 seconds idle, verify a new visible response. The lab attachment is bounded to 110 seconds. |
| Disconnect | Close mstsc and require normal protocol shutdown, channel drain, capture close and input release. |
| Retention and reconnection | The live lab terminates its desktop. Record live retention and reconnection as **NOT_TESTED**. The retained-session model is synthetic. |
| Cleanup | Require workers reaped, graphics stopped and secret copies removed. Confirm TCP 13389 is no longer listening and no trial-owned process, socket or scratch directory remains. |

The wrapper calls `stop` on the prepared session at the end. Use Ctrl+C to
cancel a foreground trial. For interrupted cleanup, use the direct launcher's
`stop` and `inspect` on the exact private path. Review the existing stage
markers and cleanup checks before any new authorization. [Detailed diagnostic
and cleanup records](RDP_NATIVE_FIRST_CONNECTION.md) · [Microsoft mstsc
command](https://learn.microsoft.com/windows-server/administration/windows-commands/mstsc)
