# Phase 19 Microsoft compatibility and dependency decision

**Retain IronRDP `bc64e60220bf0479e91fa24e3d4e1e9521d84182`.** The approved reference host completed the official current-pin build with Rust and Cargo 1.94.1. The isolated development environment had already returned `NETLINK_ROUTE: Operation not permitted`. The reference evidence applies to the saved source and artifact hashes. Candidate qualification and live Windows acceptance remain open. [Phase 19J evidence](PHASE_19J_FINAL_REPORT.md)

## Exact revision review

| Check | Evidence |
| --- | --- |
| Provenance | Candidate `a6ed971711d392f3446d7bae2b634e24577c2c12` is 66 commits ahead, with the current pin as the base. GitHub lists at most 300 paths in the compare response. The two complete lockfile blobs were fetched separately by revision. |
| Full lockfile inventory | Compared every package entry by name, version and source, including dependency lists and checksums. The current blob `cbeccfd43d15298cdfbc01b8ce488d4c22d6af41` contains 755 entries and the candidate `bb05ca214632e411ab151550ee107d24f5a5947a` contains 777. The diff adds 242 entries, removes 220, and modifies 103 at identical package coordinates. This is a workspace-wide delta. Feature-resolved Linux attribution and transitive license approval remain pending the locked build. |
| Security dependencies | SSPI 0.23.0 → 0.23.1, rustls 0.23.41 → 0.23.46, AWS-LC Rust 1.17.1 → 1.18.2, AWS-LC sys 0.42.0 → 0.46.0, Tokio 1.52.3 → 1.54.1 and Picky rc.26 → rc.27. Both locks retain tokio-rustls 0.26.6. |
| License and compiler | MIT and Apache-2.0 license blobs match at both revisions. Both upstream toolchain files select Rust 1.94.1. The repository-level license and compiler checks passed offline. Candidate transitive MSRV and native build requirements remain unverified. |
| Linux provider | The Rust acceptor chooses the bare NTLM branch on the first token's NTLM signature. Its default Negotiate configuration explicitly excludes Kerberos and PKU2U. This supplies a synthetic NTLM provider with SPNEGO support and expects the configured identity in the matching qualified form. Windows Negotiate uses the Windows OS provider behind a Windows-only configuration. |
| Server API | `with_hybrid`, managed TLS, credential validation, connection binding and inherited-stream `run_connection` remain visible. Review server 0.13.0 → 0.14.0 integration before adoption. Candidate adds early ClientInfo and client session setup hooks, keyboard metadata and optional EGFX frame acknowledgment behavior. |
| Lifecycle, display and input | Candidate changes finalization and RAIL capability gating. Reactivation preserves early virtual channel messages with a 16 MiB backlog cap. Review interaction with the lab's bounded workers and verify capture, input release, dimensions, activation/frame distinction and cleanup before adopting. |
| Upstream tests | Candidate tests cover wrapped NTLM success, failed SPNEGO logon, qualified identities, authorization and reactivation backlog. SSPI adds an in-memory client/server test for mechanism-list MIC completion before public-key binding. Windows-only tests include v5 minimum, wrong password and wrong TLS key. The Rust backend's minimum version and negative binding behavior still need qualification against the exact locked feature set. |

[Exact comparison](https://github.com/Devolutions/IronRDP/compare/bc64e60220bf0479e91fa24e3d4e1e9521d84182...a6ed971711d392f3446d7bae2b634e24577c2c12) · [Candidate commit](https://github.com/Devolutions/IronRDP/commit/a6ed971711d392f3446d7bae2b634e24577c2c12) · [Acceptor tests](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-testsuite-core/tests/server/acceptor.rs) · [SSPI fix #689](https://github.com/Devolutions/sspi-rs/pull/689)

## Reversible qualification

The manifest-checked [dependency pins](../../experiments/native-rdp/dependency-pins.json) name the baseline and candidate separately. The normal runner selects `default`. Candidate preparation records both exact revision and lock blobs plus the upstream license and toolchain blobs in a private engineering checkpoint. Preparation is offline.

```bash
tools/rdp-engineering.sh --prepare-candidate
tools/rdp-engineering.sh --mode reference --qualify-candidate
```

The second command includes preparation. On the approved reference host it checks both manifests and the regression suites, then runs the existing namespace and descriptor gates before fetching or compiling. It verifies the fetched commit and blobs, builds the candidate with the locked `ironrdp-server --no-default-features --features helper` package and runs the integrated example tests frozen. It then runs IronRDP's focused upstream acceptor suite frozen and the application's existing private-loopback fixture with that same server binary. The local FreeRDP fixture exercises TLS pin rejection, wrong-identity rejection, the positive frame and disconnect, and cleanup. The upstream acceptor suite exercises bare and wrapped CredSSP with synthetic credentials. Direct mstsc NLA remains a supervised criterion. [Upstream test target](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-testsuite-core/Cargo.toml) · [Upstream acceptor implementation](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-acceptor/src/credssp.rs)

The candidate build directory retains a private `license-closure.tsv` and the checkpoint records its SHA-256. It lists Cargo's host-target normal and build dependency closure, enabled features, declared license and repository. Treat missing declarations as review items. Resolve relevant notices and license files against the exact locked sources and review native build inputs separately. The workspace lock inventory and repository-level MIT/Apache-2.0 match provide earlier provenance evidence. [Cargo dependency tree](https://doc.rust-lang.org/stable/cargo/commands/cargo-tree.html)

The qualification command exits nonzero while `candidate-review` is **BLOCKED**. Even with `candidate-build PASS_BUILD`, verify the exact Linux path for the CredSSP v5+ floor, confidentiality, failure on TLS binding mismatch, SPNEGO MIC, rejection of wrong credentials, and delegated credential provenance through application authorization. Windows-only provider tests leave those Linux criteria open. Obtain the license review and supervised mstsc and cleanup evidence for the same source, revision and artifacts in an approved qualification path before seeking explicit dependency approval. This candidate run is outside the supervised wrapper's build selection.

After those criteria and explicit approval, make promotion a reviewed source change. Set `default` to `candidate` in the pins file, retain both records, regenerate that manifest entry, and build a fresh reference bundle. Review any app API changes in the same change. The saved baseline artifacts continue to document the original build. For rollback, restore `default` to `baseline` and restore baseline-compatible application bindings as part of the reviewed rollback. From the checkout, refresh the pin manifest entry and run a fresh guarded validation after either decision.

```bash
(
  cd experiments/native-rdp
  pin_entry=$(sha256sum dependency-pins.json)
  sed -i "/  dependency-pins[.]json$/c$pin_entry" SOURCE-SHA256SUMS
)
tools/rdp-engineering.sh --mode reference --full
```

Phase 18C.6.4 observed TCP admission followed by connector exit before the application's authentication decision. Windows SSL and front-auth events include 8199, 519 and 516. Later connect timeouts may be separate attempts after the one-shot listener closed. The initiating stage and client token mode remain unproven. [Phase 18C.6.4 evidence](PHASE_18C64_MSTSC_COMPATIBILITY.md)

## Certificate provisioning

Use an operator-provided short-lived leaf with IP or DNS SAN matching the exact endpoint, a matching private key, ordered intermediate certificates if needed, and an explicit trust bundle from the already trusted laboratory CA. The Windows operator must independently establish trust using the existing mstsc policy before submitting the one-time credential. Local verification cannot establish Windows trust or revocation policy. Use an isolated file bundle with restrictive owner permissions. Record only the leaf SHA-256 and the outcome. The existing self-signed trial workflow remains available for its established laboratory policy.

The offline `--certificate-readiness` action and the engineering trial use
the same verifier. It imports the supplied material into a fresh private
directory and performs a bounded TLS handshake over memory BIOs. The client
context loads only the supplied CA certificates, requires a valid server
certificate and checks the exact endpoint through SAN with common-name
fallback disabled. It compares the leaf and key through the TLS handshake.
OpenSSL checks the leaf validity window and requires explicit `CA:FALSE`,
`digitalSignature` and `serverAuth`. The IronRDP helper expects an
unencrypted PEM PKCS#8 private key.
Preparation and start both check the configured identity. The supervised
Windows gate still applies.

For a reproducible lock audit in a trusted clone containing both exact
revisions, compare the complete files with `git diff <current> <candidate> -- Cargo.lock`.
Check the package closure specifically for
`ironrdp-server --no-default-features --features helper` on Linux before
approving transitive licenses or minimum supported Rust versions.
