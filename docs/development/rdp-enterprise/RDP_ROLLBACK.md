# Rollback to the known-good RDP milestone

Preserve the two read-only binaries and saved Cargo files. The reviewed overlay uses the separate executable name `omarchy-enterprise-hypr-rdp`.

| Source | Expected executable SHA-256 |
| --- | --- |
| `~/lab/known-good/hypr-rdp` | `7bbee0b050c4619b6e12beb7e9eff578c8691f28150adbf92c7bfa731cb8ebc7` |
| `~/Projects/hypr-rdp-reference/target/release/hypr-rdp` | `2ecee3b4596666e4dd1e3dca793587d2f24ce2d51b90c9d4d907e716ddc9fd66` |

1. Stop the isolated experimental instance. Verify its listener has stopped and its managed output is gone. Preserve only sanitized observations.
2. Verify the saved checksum and the saved dependency files against the dependency inventory. Copy the verified executable into a new private lab rollback slot for use. Verify the copy's digest and leave the immutable original in place.
3. Use a saved or independently recreated, credential-free baseline configuration for the lab. Supply the certificate and credentials separately. Restore the 1600×900, 30 FPS cap, 10 Mbps, AVC420 reference profile. Choose the lab compositor's approved capture target. Use the existing NTLMv2 Windows lab client configuration.
4. Repeat TLS/NLA, input and desktop activation checks in the isolated lab. The earlier success occurred on a physical-output capture at those settings. Match that condition only in a dedicated lab environment approved for it.
5. Keep production readiness closed. If the restored build also fails, preserve the two known hashes and determine which lab condition diverged before recording a result.

The original build remains useful for the controlled NTLMv2 A/B comparison. Use the exact same settings for each reference. The existing live milestone belongs to the saved binary. [Binary and lockfile provenance](PHASE_28_BASELINE_REPORT.md)
