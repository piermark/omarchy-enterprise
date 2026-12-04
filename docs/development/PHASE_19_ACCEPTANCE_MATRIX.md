# Phase 19 feature-by-feature acceptance

PASS_OFFLINE denotes a source, configuration or offline regression check. PASS_BUILD denotes the official guarded build. PASS_SYNTHETIC denotes a controlled application fixture. PASS_LIVE denotes an observed reference-platform result and identifies its phase. FAIL denotes an exercised criterion that failed. BLOCKED denotes an unmet prerequisite or unavailable capability. NOT_TESTED denotes an unexercised criterion. DESIGN_ONLY denotes a design or policy without a qualified runtime. OPERATOR_REQUIRED denotes a supervised or administrator gate.

| Feature | Status | Evidence and remaining gate |
| --- | --- | --- |
| Exact IronRDP pin, license and lock | PASS_OFFLINE | Preserved `bc64e60220bf0479e91fa24e3d4e1e9521d84182`. Candidate reviewed independently. |
| Candidate Linux SPNEGO/NTLMv2 | BLOCKED | Upstream source and test coverage confirmed. Exact integrated build, locked Linux dependency/license closure, MIC, binding, v5+, provenance and negative credential criteria remain open. |
| Official integrated current-pin build | BLOCKED | Bubblewrap returned NETLINK_ROUTE operation not permitted before any retrieval or compile. Phase 18C.6.3 build results apply to that older bundle. |
| Native TCP admission at 13389 | PASS_LIVE (Phase 18) / NOT_TESTED (Phase 19) | One approved source was admitted in Phase 18C.6.3. Current-source live trial is supervised. |
| Production TCP 3389 and source restriction | PASS_OFFLINE / DESIGN_ONLY | Default port, restricted plan and conflict check are implemented. Production listeners and firewall application are pending. |
| Direct IP and DNS | PASS_SYNTHETIC / NOT_TESTED | CA fixture verifies both forms using SAN. DNS routing and the exact peer in mstsc require supervision. |
| Native Microsoft client without extra transport software | NOT_TESTED | Earlier TCP admission reached the installed client and ended before application authentication. A full desktop connection remains outstanding. |
| Server certificate issuance and trust | PASS_SYNTHETIC / OPERATOR_REQUIRED | Imported chain, key and explicit CA verified locally. Windows must verify the live leaf under existing policy before credential submission. |
| TLS peer validation and TLS 1.2/1.3 | PASS_SYNTHETIC / NOT_TESTED | Existing memory BIO fixtures cover peer rejection and TLS 1.2. The CA import path passed local TLS verification. The current native Windows TLS handshake is unverified. |
| Mandatory NLA and delegated provenance | BLOCKED | Source and existing synthetic validation remain. Official current-source IronRDP tests and live client negotiation are pending. |
| One-time synthetic account | PASS_SYNTHETIC / NOT_TESTED | Fresh bounded credential lifecycle, negative fixtures and local cleanup verified. Positive mstsc NLA has not been reached. |
| Local Linux sign-in | PASS_SYNTHETIC / DESIGN_ONLY | Synthetic distinct local UID, enabled state, TLS/NLA evidence, account check and group policy. OS-backed NLA and PAM session adapter pending. |
| Active Directory and qualified identities | PASS_SYNTHETIC / BLOCKED | Synthetic Kerberos evidence, qualified-name policy and stable SID mapping. Real server provider, account checks and AD trial pending separate approval. |
| Login, inspection and termination roles | PASS_SYNTHETIC | Independent roles and account rejection tested. Real admin authorization and durable audit need acceptance. |
| Independent Hyprland and Foot | PASS_LIVE (Phase 18) / NOT_TESTED (Phase 19) | Private compositor and mapped application previously observed before TCP. Current-source authenticated allocation remains unverified. |
| Session ownership and binding | PASS_SYNTHETIC / NOT_TESTED | Synthetic ownership and stale attachment rejection tested. Current mstsc application binding pending. |
| RDP activation and first server frame | NOT_TESTED | Neither reached in the supervised mstsc baseline. Current operator trial records them separately. |
| First frame visible in mstsc | NOT_TESTED | Requires operator observation of the isolated session. A local Wayland snapshot already exists from Phase 18. |
| Disconnect cleanup | PASS_LIVE (Phase 18) / NOT_TESTED (Phase 19) | Earlier incomplete connection released capture/input, reaped workers and removed credentials. Normal authenticated shutdown still needs evidence. |
| Session retention, reconnect and expiry | PASS_SYNTHETIC / DESIGN_ONLY | Independent generations and owners verified. The one-shot lab ends its desktop. Real retained-session transport remains pending. |
| Session quotas | PASS_SYNTHETIC / DESIGN_ONLY | Overall/per-owner limits, inactivity, retention and memory/CPU/disk sample handling tested. Kernel/process/filesystem limits for production pending. |
| Intel UHD 770 rendering | PASS_LIVE (Phase 18) / NOT_TESTED (Phase 19) | i915, DMA-BUF, GBM, EGL/GLES, pixel validation and private Aquamarine observed. No current-source performance or video encode result. |
| AMD, NVIDIA and hardware video encode | NOT_TESTED / DESIGN_ONLY | Vendor-supported interfaces reviewed. No real device or encode-in-RDP evidence. |
| 1280×720 | PASS_LIVE (Phase 18 local) / NOT_TESTED (mstsc) | Existing approval and local capture fit the 4 MiB worker. Interactive client and sustained Phase 19 evidence pending. |
| 1920×1080, 2560×1440, 3840×2160 | DESIGN_ONLY | Interactive backing file exceeds 4 MiB for each. Existing separate benchmark profiles require their own gates. |
| Frame pacing, damage, backpressure and telemetry | PASS_SYNTHETIC / NOT_TESTED | Existing bounded pipeline, damage model and 43 benchmark summary fixtures. Phase 19 measured target remains open. |
| Keyboard US, Italian and Polish | PASS_OFFLINE / NOT_TESTED | Existing virtual input/keymap self-test. Real mstsc layout, focus, response and key-up pending. |
| Pointer, buttons and vertical wheel | PASS_OFFLINE / NOT_TESTED | Synthetic input bridge covers each. Real client delivery and idle interaction remain open. |
| Horizontal wheel | BLOCKED | Bridge supports its axis. Current pin omits the Windows-facing capability flag. |
| Clipboard text and policy | PASS_SYNTHETIC / DESIGN_ONLY | Fixture enforces direction, UTF-8 bytes and attachment. No native clipboard factory registered or authorized live evidence. |
| Drive redirection | PASS_SYNTHETIC / DESIGN_ONLY | Owner-scoped local fixture, traversal/symlink and stale lease rejection. No native RDPDR adapter or live transfer. |
| Audio output and input | DESIGN_ONLY | Output factory exists upstream. Session-scoped opt-in, capture capability and live tests remain open. |
| Service validation, start/stop/restart and removal | PASS_OFFLINE / DESIGN_ONLY / BLOCKED | Dry-run policy and dormant unit guards checked. systemd verification blocked at socket setup. Production lifecycle binary and authorized host acceptance pending. |
| Firewalls and port conflicts | PASS_OFFLINE / DESIGN_ONLY | Scoped UFW, Firewalld and generic plans plus passive check. No applied rules or deployment test. |
| Control Center status and policies | PASS_OFFLINE / NOT_TESTED | Existing read-only model, unit observation and Italian messages tested. Full graphical check and deployment actions pending. |
| Guided installation | PASS_OFFLINE | Existing guided flow displays optional review and leaves activation disabled. A clean install can skip it. Live deployment stays gated. |
| Public source and packaging | PASS_OFFLINE / DESIGN_ONLY | Manifest parity and clean source export tests. Native lab, Phase 19 metadata and unit remain outside the public allowlist. Production package integration and upgrade/removal test pending. |
| Production release | BLOCKED | Secure Windows acceptance, qualified Linux/AD providers, isolated production broker/service, required live controls and authorized deployment remain open. |
