# Omarchy Enterprise 0.6.0 operator runbook

## Review the application package

Use a disposable Omarchy system. Keep a package and configuration recovery checkpoint before installation or upgrade. Compare the package SHA-256 with the engineering report and inspect the archive with `pacman -Qip` and `pacman -Qlp`. The development archive is unsigned. Use the organization's approved package signing and verification process for isolated installation. Preserve the normal package signature policy. The signed bootstrap workflow in the source requires an independently verified signer fingerprint, a detached signature and a trusted release keyring.

In the isolated administrator environment, install the approved archive with `pacman -U -- "$APP_PACKAGE"`. Confirm `omarchy-enterprise --version` reports `v0.6.0`. Open the installed Enterprise Installer or run `omarchy-enterprise provision-wizard --native` as the desktop user. The example units are shipped in `/usr/share/omarchy-enterprise/examples`. The examples have no automatic activation.

## Review and stage RDP

Set `POLICY` to an approved private copy of `remote-desktop.workstation.example.json` or the AD or multiuser equivalent. Use reserved names and synthetic accounts for lab evidence. The following commands inspect local configuration and do not start an inbound service.

```sh
omarchy-enterprise remote-desktop --policy "$POLICY"
omarchy-enterprise remote-desktop --policy "$POLICY" --deployment-plan --check-port
omarchy-enterprise remote-desktop --policy "$POLICY" --require-ready
```

A readiness exit of 1 is expected for this candidate. Use Control Center for its translated blocker list. For a selected profile, the deployment plan shows the configured private bind, TCP port and source-scoped firewall proposal. Apply source rules only after isolated-network approval and after the applicable service gates pass. Treat unavailable port checks as unresolved. A loopback-only plan can be reviewed locally.

For offline staging, set `STAGING` to a new disposable, user-owned directory with mode 0700. Use the Enterprise Installer or the CLI exactly as shown for a standalone profile. An AD review needs its own staged AD profile and dedicated group.

```sh
omarchy-enterprise provision-image --root "$STAGING" apply --profile standalone --rdp-policy "$POLICY" --dry-run
omarchy-enterprise provision-image --root "$STAGING" apply --profile standalone --rdp-policy "$POLICY" --yes
```

## Certificates

With Control Center use `rdp-tls` inside the Enterprise state directory (`${XDG_STATE_HOME:-$HOME/.local/state}/omarchy-enterprise`). For CLI-only work choose a separate private, canonical TLS directory with mode 0700. Set `TLS_DIR` to that directory, and use the exact DNS name and approved IP SANs configured in the policy. Prefer enterprise PKI on clients with approved trust. These commands reuse the same certificate store.

```sh
python -m oe.rdp_tls plan --directory "$TLS_DIR" --policy "$POLICY"
python -m oe.rdp_tls prepare --directory "$TLS_DIR" --policy "$POLICY"
```

The Python module commands above run from the source checkout or from `/usr/lib/omarchy-enterprise` on a packaged system. The automatic mode generates an atomic 0600 bundle. For enterprise PKI use `prepare --certificate "$CERTIFICATE" --key "$PRIVATE_KEY"` with approved files, then use `plan --trust-anchors "$APPROVED_CA_FILE"` to verify the chain from the approved CA. Confirm that mstsc independently accepts the certificate and endpoint name. Expired, mismatched, unsafe or renewal-due material needs review before live tests. Keep all private material inside its designated store and protected backups.

## Isolated live acceptance

1. Obtain authorization for a disposable Windows mstsc client, a separate Omarchy lab compositor, an approved synthetic test identity, an endpoint limited to the lab and independently trusted TLS material. Compare the Phase 39 binary SHA-256 with the engineering report. Use a disposable launch location and leave the reference binaries intact.
2. Generate a lab graphics fragment with `omarchy-enterprise remote-desktop --policy "$POLICY" --graphics-toml > "$LAB_CONFIG"`. Use the explicit approved private lab bind, initially TCP 13389. In the independent lab session, run the exact Phase 39 engine with `--config "$LAB_CONFIG" --bind "$LAB_BIND" --auth-mode configured --username rdp-lab --password-file "$LAB_PASSWORD_FILE" --cert "$LAB_CERTIFICATE" --key "$LAB_PRIVATE_KEY"`. The operator supplies a fresh synthetic password file with mode 0600. Keep credentials, private material and authentication traces out of the acceptance evidence.
3. Exercise unmodified mstsc with valid NTLMv2 and wrong credentials, wrong SAN or untrusted certificate, and a client attempt without NLA. Confirm the valid case reaches the intended desktop, and the negative cases fail before desktop access. Confirm QHD and automatic resolution, keyboard and mouse, DMA-BUF, EGFX AVC420 and Intel VA-API with sanitized graphics evidence. Verify requested channel policies, reconnect and output cleanup separately. Stop the lab engine and verify that the listener and temporary output are gone.
4. After the provider and routing gates close, exercise an authorized AD member, nonmember, disabled account, unknown account, wrong realm and directory outage against an isolated AD environment. Verify fresh NLA and TLS on reconnect, allowed-source enforcement and the approved isolated use of TCP 3389.
5. After a supported workstation supervisor is available, check same-owner application preservation, different-owner refusal, timeout and stale attachment revocation. Observe physical display and input from the local seat during remote capture and input. Validate authenticated local recovery and failure cleanup. Qualify multiuser separately with two distinct OS identities, two runtime environments, independent clipboard/audio, resource limits, reconnect and administrative termination.
6. Record the engine digest, package version, test case and sanitized outcome in the [acceptance matrix](ACCEPTANCE_MATRIX.json). Mark `PASS_LIVE` only for an observed case on the identified artifacts.

## Upgrade, rollback and uninstall

Back up the current package, the protected Enterprise state directory and any approved TLS generation in a private administrator-controlled location. Store the existing policy separately from the migrated output. This preserves the rollback point even if package or application startup fails.

```sh
umask 077
omarchy-enterprise remote-desktop --policy "$OLD_POLICY" --migrate-policy > "$NEW_POLICY"
omarchy-enterprise remote-desktop --policy "$NEW_POLICY" --deployment-plan
omarchy-enterprise provision-image --root "$STAGING" apply --profile standalone --rdp-policy "$NEW_POLICY" --yes
omarchy-enterprise provision-image --root "$STAGING" remove --component remote-desktop --yes
omarchy-enterprise provision-image --root "$STAGING" rollback --yes
```

The staging journal keeps each managed before/after state. An upgrade of the same staged profile carries its recorded RDP review forward when no replacement is supplied. Rollback reverts the most recent staged operation. Review `provision-image --help` and use the existing recovery action if a transaction was interrupted. In an isolated package rollback, stop the lab process, confirm its listener has gone, reinstall a verified prior package with Pacman and restore the matching private configuration checkpoint. For complete removal use the staging remove action and remove only the approved package with Pacman in the disposable system. Review optional local state and lab files individually. Validate installation, upgrade, uninstall and rollback with the package manager and Control Center, in addition to the staged configuration checks.

## Troubleshooting

| Observation | Check |
| --- | --- |
| RDP requested and service blocked | Read `production_readiness.blocked_by`. Package installation leaves production activation gated. |
| AD identity is refused | Check the categorical provider or directory reason. An NSS miss alone cannot distinguish absence from an outage. Confirm the configured realm, dedicated group and approved SID-to-UID authority. |
| Certificate missing or expired | Review the configured TLS store path, ownership, permissions, SANs, expiration and renewal action. Verify client trust independently. |
| Port conflict | Use the read-only deployment plan. Resolve ownership of the conflicting listener through the isolated operator. |
| Session listing unavailable | The candidate exposes broker status in synthetic tests. A supported session supervisor, routing adapter and administrative grants are required for live status. |
| Lab graphics differ from the reference | Verify the exact engine digest, profile, encoder, negotiated resolution and previous output cleanup. |
