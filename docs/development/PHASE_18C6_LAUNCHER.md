# Phase 18C.6 · Native launcher

| Command | Behavior |
| --- | --- |
| `run.sh --build-desktop BUILD` | Builds the pinned example and native helpers through the existing build entry point. Publishes the three owner-executable files to a fresh mode-0700 directory after its checks. |
| `direct.py validate` | Requires the build path, bind IP, client IP, TCP port, profile, fixed resolution, XKB layout, private library path, expected SHA-256 and approved Windows computer name for the synthetic NTLM exchange. Checks owned executables and verifies the library offline using the graphics staging verifier. |
| `direct.py prepare SESSION` | Repeats validation in a separate empty mode-0700 directory, creates one-time TLS and credential files and reports the certificate fingerprint. Preparation expires for activation after 15 minutes. |
| `direct.py inspect SESSION` | Reports the fixed lifecycle state and the certificate fingerprint for an idle preparation. Flags a leftover active state when it can acquire the exclusive lock. |
| `direct.py start SESSION --authorize-direct-rdp` | Revalidates, checks the local bind IP and starts the private workers. Opens the exact endpoint only after readiness, while an operator supervises the terminal. |
| `direct.py stop SESSION` | Removes an unused preparation's secrets or requests active shutdown and waits up to 15 seconds for the owner. May also recover secrets after an interrupted launcher. Ctrl+C requests shutdown from the foreground terminal. |

The launcher reports the exact `DIRECT_SERVER=IP:13389` and bounded state, admission, worker and cleanup records on stderr. The certificate fingerprint is public metadata. The token and TLS private key stay in the private session directory until cleanup. The operator reads the token only in a private unrecorded terminal. The directory lock prevents concurrent starts and prevents a stop operation from deleting files under an active worker. The metadata remains available for inspection after the secrets are removed. A new invitation requires a fresh session directory.

Validation, preparation, certificate inspection, activation gates, expiry, state handling and cleanup have **PASS_OFFLINE** evidence. The supervised listener is **NOT_TESTED**. [Exact operator commands](RDP_NATIVE_FIRST_CONNECTION.md)
