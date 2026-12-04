# Phase 28A baseline and reproducibility

The saved v0.1.9 executable matches the candidate build byte for byte. The original executable also matches its expected digest. Both remain in their original locations.

| Reference | SHA-256 |
| --- | --- |
| Saved and candidate executable | `7bbee0b050c4619b6e12beb7e9eff578c8691f28150adbf92c7bfa731cb8ebc7` |
| Saved and candidate Cargo.toml | `d35d7203449f933ccb5aca9a7147666beb504dafcd42138eea2050211aef08d3` |
| Saved and candidate Cargo.lock | `bfdba0ebe44ab8c0174af5adf4aa8f7756b604a13fcc9670a9bf274fea19e8e5` |
| Original executable | `2ecee3b4596666e4dd1e3dca793587d2f24ce2d51b90c9d4d907e716ddc9fd66` |

The saved checksum manifest verified the executable. Independent hashes verified the saved Cargo files. The candidate lockfile uses format 4 and records SSPI 0.23.1. The original records 0.23.0. The candidate release fingerprint records the default Cargo features `vaapi` and `client-to-server`.

The original source is hypr-rdp commit `952870d42bd33d8da4b4a0497a36f18bb1e06f6b`. The candidate commit `42a80054635d32edbdf485f6f3dc8b2df6cd05d8` adds the upstream AUR version and archive checksum update. The candidate working tree moves 13 IronRDP manifest references from `bc64e60220bf0479e91fa24e3d4e1e9521d84182` to `a6ed971711d392f3446d7bae2b634e24577c2c12`, refreshes Cargo.lock, and adapts the two EGFX factory method signatures for the new `GfxContext`. The unused `factory.rs.orig` sidecar is outside the build. The inventory includes every lock entry, dependency edge, available package checksum, license declaration and exact lockfile delta. [Dependency inventory](RDP_DEPENDENCY_INVENTORY.json)

The host reported a Core i5-13500, Intel UHD Graphics 770 and roughly 16 GB of RAM. Installed versions were Omarchy 4.5.0, Hyprland 0.56.2, Mesa 26.2.5, Intel media driver 26.3.5, PipeWire 1.6.9 and Rust 1.94.1. PCI and package observations establish inventory. Per-session device access and encoder initialization require isolated verification.

## Operator-reported live milestone

On December 2, 2026, Microsoft mstsc reached the Hyprland desktop after the client switched to NTLMv2. TCP and TLS completed, HYBRID_EX and CredSSP v6 were observed, and NTLMv2 authenticated. Desktop activation at 1600×900, mouse, keyboard and Italian layout worked. The operator reported a fast and responsive desktop. EGFX AVC420, DMA-BUF zero-copy capture and Intel VA-API initialized with a 10 Mbps bitrate setting and a 30 FPS cap. One earlier attempt ended with BrokenPipe.

The live scope covers the observed desktop configuration. Delivered FPS, enterprise certificate trust, minimum CredSSP enforcement, AD, console protection and multiuser isolation remain unverified. A controlled A/B comparison using the same NTLMv2 client, certificates and display settings is still pending. The connection does not establish that the IronRDP revision change caused the success. [Rollback procedure](RDP_ROLLBACK.md)
