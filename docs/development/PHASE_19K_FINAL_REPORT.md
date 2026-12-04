# Phase 19K — Final RDP compatibility gate

**Candidate build evidence verified. Supervised mstsc remains BLOCKED.** IronRDP `a6ed971711d392f3446d7bae2b634e24577c2c12` uses a Linux CredSSP provider that supports peer versions below 5. The mandatory minimum version gate requires a supported provider change. The first interactive Hyprland desktop in mstsc remains unverified.

## Verified evidence

The private run is `/tmp/oe-rdp-engineering-o0to_qo6` and its build directory is `candidate-build-dq2qsm6z`. The checkpoint records source digest `de67bfa383fb6fd5bfcffae664b54781abac61a06b2c56b4bbba976527fb3957`, candidate lock blob `bb05ca214632e411ab151550ee107d24f5a5947a`, and `candidate-review BLOCKED`. Both source manifests and the run digest matched before the Phase 19K changes. The upstream lock, MIT/Apache license and toolchain blobs matched candidate provenance. [Candidate lockfile](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/Cargo.lock)

| File | Recomputed SHA-256 |
| --- | --- |
| `checkpoint.json` | `e607cf3bb69ee7a2501ada72ef176701cfa4ce36c8f0de02321ad21d3c400a85` |
| `server` | `32493866d89030ebe1160186cafeacef91b1c08f2dbb8c702d500a5bf5ad5cd1` |
| `capture` | `3026159465485e961a2cc3b35ae7e3a7c2421cb04d7ba4ea33e59afbd370b973` |
| `input` | `ec27da28889616377e99067377fedebf4d52a0c1770bcd7938ad1a82e6c3c31a` |
| `license-closure.tsv` | `119217e44dedc694f81d64ef265ea005879d2ef59c00fe02e202ce183ccbb058` |

The build artifacts and inventory match the checkpoint, including ownership and private modes. The saved run records 241 general Python, 151 native Python, 17 integrated Rust and 80 upstream acceptor passes. It records SPNEGO/NTLM success, negative credentials, synthetic RDP transport, wrong identity, wrong certificate pin and namespace/process/socket cleanup. The synthetic transport uses TLS-only FreeRDP. The upstream acceptor tests exercise CredSSP with a synthetic setup handler. [Pinned acceptor tests](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-testsuite-core/tests/server/acceptor.rs)

## Mandatory qualification

| Gate | Finding |
| --- | --- |
| Resolved Linux licenses | **Declarations reviewed. Notice closure remains open.** All 283 package/version entries match the candidate lock and have license and repository declarations. No Cargo declaration mandates a reciprocal license. Most offer MIT or Apache-2.0. Preserve applicable copyright, license and Apache NOTICE material, including Unicode-3.0 data notices and the combined ISC, Apache-2.0, MIT and BSD terms in AWS-LC. The exact upstream AWS-LC sys license was reviewed. The saved TSV has no per-file notices. [AWS-LC sys 0.46.0 license](https://github.com/aws/aws-lc-rs/blob/aws-lc-sys/v0.46.0/aws-lc-sys/LICENSE) · [Unicode license](https://www.unicode.org/license.txt) |
| Native license closure | The staged ELF dependencies resolve on this host to glibc (LGPL/GPL package), libgcc (GPL with GCC Runtime Library Exception), OpenSSL (Apache-2.0), Wayland, xkbcommon, libffi and Brotli (MIT), zlib (Zlib), and Zstandard (BSD/GPL package). The build uses MIT Wayland protocol XML, including the two vendored input protocols, and Apache-2.0 FreeRDP/WinPR for tests. Exact reference-host build and bundled notices, including any statically linked native components, remain to be reconciled. The private Aquamarine library requires its own provenance and notices. [GCC runtime exception](https://gcc.gnu.org/onlinedocs/libstdc++/manual/license.html) |
| Linux CredSSP v5+ | **BLOCKED.** The managed Hybrid path calls the Rust acceptor's `CredSspServer::new` with no minimum peer version parameter. SSPI 0.23.1 advertises v6 and enforces a stable peer version within the exchange. Its binding code still selects the legacy form for a peer below v5. `new_with_version` controls the local advertised version. The application validator runs after negotiation and receives credentials and origin. It has no peer version to enforce. [Pinned IronRDP acceptor](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-acceptor/src/credssp.rs#L220-L249) · [SSPI 0.23.1 version handling](https://github.com/Devolutions/sspi-rs/blob/sspi-v0.23.1/src/credssp/mod.rs#L1347-L1416) |
| Confidentiality and TLS key binding | **Source-reviewed. Runtime gate open.** The application uses managed rustls TLS, disables TLS key logging and supplies the leaf public key. SSPI decrypts delegated credentials after key binding and rejects a mismatched v5+ binding hash. The existing wrong-pin case verifies certificate pin rejection in the TLS-only fixture. The locked direct Linux path still needs its own rejected-binding and protected-delegation evidence. [Pinned server](https://github.com/Devolutions/IronRDP/blob/a6ed971711d392f3446d7bae2b634e24577c2c12/crates/ironrdp-server/src/server.rs#L1887-L1917) · [SSPI binding and credential protection](https://github.com/Devolutions/sspi-rs/blob/sspi-v0.23.1/src/credssp/mod.rs#L1466-L1567) |
| SPNEGO MIC | **Source-reviewed. Runtime gate open.** The locked Negotiate implementation verifies a required mechanism-list MIC and rejects its omission in the applicable non-guest path. The saved wrapped-NTLM pass exercises successful negotiation. There is no separate negative MIC evidence from the direct application path. [SSPI 0.23.1 Negotiate acceptor](https://github.com/Devolutions/sspi-rs/blob/sspi-v0.23.1/src/negotiate/server.rs#L135-L234) |
| Mandatory NLA and delegated authorization | **Partial.** The saved integrated tests cover Hybrid/Hybrid Ex selection, TLS-only offer refusal and the application validator's rejection of Client Info provenance and wrong synthetic credentials. Upstream tests cover delegated credential origin and authorization timing. A direct Hybrid handshake through the application's validator and desktop binder remains unverified end to end. |

Ten focused offline tests passed in Phase 19K. They exercised the candidate gate, baseline selection, isolation-denial refusal, explicit-CA DNS/IP SAN validation, wildcard-only SAN rejection, TLS over memory BIOs, foreground authorization and secret cleanup. The current gate refuses a positive checkpoint status while the pinned implementation is blocked. The candidate command also rejected the preserved run as stale after the launcher and certificate-check changes. Those files remain valid evidence for their recorded source. A fresh guarded candidate build on the approved reference host is required for changed source or dependency inputs. Stop when the official guard reports an isolation denial.

## Supervised candidate trial

Once `candidate-review` passes, use the candidate-specific command from an unrecorded foreground terminal on the approved reference host. Use the private current-source run from the existing reference `--qualify-candidate` workflow. The command checks the ordered reference stages, candidate provenance, build hashes and license inventory before preparing a session. It repeats the checks before start. Both supervisors must be ready before typing `START` to authorize the one-shot listener on TCP 13389.

```bash
tools/rdp-engineering.sh --mode supervised --supervised-candidate-trial --run-dir "$oe_candidate_run" \
  --bind-ip "$oe_bind" --client-ip "$oe_client" --credential-domain "$oe_computer" \
  --certificate-name "$oe_endpoint" --trusted-tls "$oe_chain" "$oe_key" "$oe_ca" \
  --private-library "$oe_aquamarine" --library-sha256 "$oe_library_sha256"
```

`oe_bind` is the approved local IPv4, `oe_client` is the source IPv4 seen by the host, and `oe_computer` is the approved Windows computer name. Supply the verified private Aquamarine path and its lowercase SHA-256.

- Set `oe_endpoint` to the exact fully qualified DNS name with a matching DNS SAN, or the bind IPv4 with a matching IP SAN. DNS must resolve to the approved bind address. An explicit SAN is required.
- Supply a short-lived leaf issued under a CA already trusted by the approved Windows client. The leaf must declare `CA:FALSE`, `digitalSignature` and TLS `serverAuth`. It must be currently valid with more than 175 seconds of remaining validity at verification.
- Supply an absolute path to each owner-only regular file, mode `0400` or `0600`. Use a PEM chain with the leaf first and required intermediates in issuer order (up to 8,192 bytes), its matching unencrypted PKCS#8 PEM key (up to 8,192 bytes), and a separate PEM bundle containing distinct CA trust anchors (up to 65,536 bytes). Local verification uses only that bundle and prints the leaf DER SHA-256.
- In `mstsc.exe /public`, use one display and disable device and resource redirection. Connect once to `oe_endpoint:13389` after `DIRECT_LISTENER=OPEN`. Require Windows to verify the exact peer and chain under existing policy, including applicable revocation checks. Compare the SHA-256 of the certificate presented on that connection with the printed value before providing the one-time `COMPUTERNAME\oe-lab` credential. Cancel if peer verification cannot precede delegation, existing trust fails, a warning override is required or saved/default credentials could be supplied. [Windows acceptance worksheet](PHASE_19_WINDOWS_ACCEPTANCE.md) · [Microsoft mstsc](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/mstsc)

Record source admission, NLA and delegated authorization, binding, activation, visible Hyprland frame, keyboard/pointer interaction, disconnect and cleanup for that single attempt. A passing candidate trial supplies acceptance evidence. Dependency promotion requires a separate explicit decision and fresh guarded validation of the promoted source. The default remains `bc64e60220bf0479e91fa24e3d4e1e9521d84182`. The prior baseline in `/tmp/oe-rdp-engineering-k49dfs7a/build-omvxn6in` still matches its checkpoint and remains available as reference evidence. [Baseline evidence](PHASE_19J_FINAL_REPORT.md)
