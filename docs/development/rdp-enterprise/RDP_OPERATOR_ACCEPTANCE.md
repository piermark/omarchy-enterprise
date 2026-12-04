# Isolated mstsc acceptance

Use a disposable Hyprland lab instance with its own user, runtime, applications and compositor socket. Use a separate Windows lab client with NTLMv2 already configured and a certificate that the client verifies for the selected laboratory endpoint. Use a synthetic configured account and an operator-supplied password file protected with mode 0600. Keep credentials, private keys and raw authentication events outside acceptance records. Use the same Windows client configuration for the original, saved and new binaries.

## Prepare and launch

1. Recheck the two reference digests before comparison. Build the separately named Enterprise engine and validate the policy in the lab. Prepare an approved PEM certificate and private key. The certificate tool can review an approved CA file without changing a trust store.
2. Copy the packaged workstation example into the private lab working directory as `policy.json`. Set the intended graphics profile, resolution, scale and restrictions. Export a graphics fragment. It contains only graphics and channel options.

   ```sh
   omarchy-enterprise remote-desktop --policy policy.json --deployment-plan
   omarchy-enterprise remote-desktop --policy policy.json --graphics-toml > lab.toml
   ```

3. In the environment of the independent lab compositor, set the shell variables below to the isolated endpoint and approved files. Use the exact IP and port approved for the lab and enter that endpoint from mstsc using a name or IP covered by the certificate. Start one process at a time. Stop it and confirm output removal between runs.

   ```sh
   RUST_LOG=off,oe_rdp_graphics=info omarchy-enterprise-hypr-rdp \
       --config "$LAB_CONFIG" --bind "$LAB_BIND" --auth-mode configured \
       --username rdp-lab --password-file "$LAB_PASSWORD_FILE" \
       --cert "$LAB_CERTIFICATE" --key "$LAB_PRIVATE_KEY"
   ```

   Use explicit config files and separate launch slots for the original and saved binaries. Those engines do not enforce the Enterprise overlay options. The controlled A/B run uses the same fixed input, certificates, NTLMv2 policy and graphics. Record the status for each attempt without changing client settings between variants. [Immutable rollback references](RDP_ROLLBACK.md)

## Exercise and record

| Test | Expected evidence |
| --- | --- |
| Native mstsc and NTLMv2 | Trusted TLS, required NLA, desktop activation, wrong credential refusal before desktop access |
| Certificate review | Trusted DNS or IP SAN succeeds. Wrong identity or unavailable trust fails on the client |
| Profiles | 1920×1080 at 60 FPS target, 2560×1440 at 60 FPS target, 3440×1440, and 3840×2160 at both 30 and 60 FPS targets |
| Display Control | Move between windowed and fullscreen, resize repeatedly, reject an over-limit or non-integral request, confirm old input geometry and recovery |
| Fixed and HiDPI | Fixed stays at the administrator size, use 2× and a valid fractional mode, check aspect ratio and corner-to-corner pointer mapping |
| Keyboard and input | Verify layout, modifiers and releases, including Italian where configured |
| GPU and fallback | Validate selected encoder using approved graphics-only evidence, and test the software policy in a separate run |
| Sustained delivery | Run the same moving-content workload for a fixed 30-second interval. Record acknowledged EGFX FPS, ack latency and client-rendered FPS if the client exposes it. Record CPU, memory, GPU and network readings only from actual measurements |
| Clipboard | With clipboard off verify text, images and file transfers fail both directions. With clipboard on and files off verify text and images as configured and file transfer remains off |
| Disconnect and crash | Confirm idle geometry restoration, clean reconnect and output cleanup after orderly stop. Use the isolated lab to exercise crash cleanup and reconnection |
| Rollback | Restore the saved hash-matching binary and original supported parameters, then repeat the 1600×900 milestone |

For AD, console takeover and multiuser acceptance, first obtain the supported authenticated routing and session protection integrations documented in the phase reports. Then exercise member, nonmember and disabled AD accounts, two concurrent distinct users, separate home/runtime/audio/clipboard scope, retained applications and fresh same-user reconnection. Verify different-user refusal and local presentation/input isolation while remote capture and input are active. Require authenticated local recovery. Record each result independently.

Use only the status vocabulary in [the acceptance matrix](RDP_ACCEPTANCE_MATRIX.json). Include backend digest, profile, and sanitized observations. Upgrade a live row to `PASS_LIVE` only after observing that exact case in the isolated lab.
