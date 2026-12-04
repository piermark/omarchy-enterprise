# First supervised Windows Remote Desktop connection

The first acceptance target is one mstsc session showing a new 1280×720 Hyprland desktop and fullscreen Foot terminal. Check rendering, keyboard, mouse, 60 seconds of idle behavior, disconnect and cleanup. Use one-time TLS lab credentials and the US layout for the first attempt. The Windows result is **NOT_TESTED**.

The operator's Cycle 2 verification built and staged the pinned server, capture and input binaries and passed all 14 Rust example tests. That was a build and regression run. This procedure supplies the live Windows evidence for [Phase 18C.5](PHASE_18C5_FINAL.md).

## 1. Approve the lab and verify prerequisites

Approve the unprivileged reference checkout, temporary build and session directories, the use of the already verified private Aquamarine library and render node, and the isolated graphics and protocol workers. Approve the existing SSH route, Windows client and one-shot Windows loopback relay separately. Supervise the Windows certificate decision and deliberate test input. Any host deployment, identity or directory change, policy change, trust-store import, firewall change, network listener exposure or persistent service requires separate approval and is outside this procedure. Continue only on a client that already permits the per-connection TLS configuration and the relay script.

Use the reference Omarchy Linux host with Hyprland 0.56.2, Aquamarine 0.15.1, the already-qualified private render-node library and its trusted checksum, FreeRDP/WinPR 3.32.2, and Rust/Cargo 1.94.1. The build fetches IronRDP at `bc64e60220bf0479e91fa24e3d4e1e9521d84182` and uses its checked Cargo.lock. It needs access to its upstream Git and Cargo dependencies. The host also needs Bubblewrap user/PID/network namespaces and descriptor handoff, the existing Wayland scanner, libwayland, xkbcommon and US keymap data, OpenSSL, Foot, Noto fonts, Bash and less. The Windows operator needs mstsc, Windows PowerShell, OpenSSH and an approved noninteractive SSH login for the same unprivileged Linux account that stages the build. Use a known SSH host key. Verify command stdout is clean so it can carry binary RDP.

Before generating credentials, run the current regression suites on the reference host. Require zero failures and check the totals for unexpected skips. This cycle expects 232 general and 115 experimental cases on a host that permits the socketpair tests.

```bash
cd "${OE_CHECKOUT:?Set the development/0.6.0 checkout}"
timeout -k 5s 90s python3 -B -m unittest discover -s tests -q </dev/null
timeout -k 5s 180s python3 -B -m unittest discover -s experiments/native-rdp -v </dev/null
```

On Windows, run from an approved PowerShell terminal. Replace the example target with the approved SSH user and host.

```powershell
$SshTarget = 'operator@approved-lab-host'
$probe = & ssh.exe -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ClearAllForwardings=yes -o ForwardAgent=no -o ForwardX11=no -o ConnectTimeout=8 $SshTarget /usr/bin/true
if ($LASTEXITCODE -ne 0 -or $probe) { throw 'SSH probe failed or produced stdout.' }
if (Get-NetTCPConnection -LocalPort 13389 -State Listen -ErrorAction SilentlyContinue) {
    throw 'Windows port 13389 is already listening.'
}
```

## 2. Prepare the private Linux session

Run on the reference host as the unprivileged lab user. The four required variables point to the checkout, existing toolchain bin directory, private library and trusted checksum file. Use a fresh build so its server can signal readiness after TLS and descriptor setup. Keep the token out of command arguments, captured logs and reports.

```bash
set -euo pipefail
umask 077
cd "${OE_CHECKOUT:?Set the development/0.6.0 checkout}"
export PATH="${OE_RUST_BIN:?Set the existing Rust 1.94.1 bin directory}:$PATH"
: "${OE_AQUAMARINE:?Set the absolute private Aquamarine library path}"
: "${OE_AQUAMARINE_CHECKSUM:?Set the trusted checksum file path}"
profile=${OE_DESKTOP_PROFILE:-terminal}
layout=${OE_KEYBOARD_LAYOUT:-us}
resolution=${OE_DESKTOP_RESOLUTION:-1280x720}
test "$(git branch --show-current)" = development/0.6.0
sha256sum --check --quiet SOURCE-SHA256SUMS
(cd experiments/native-rdp && sha256sum --check --quiet SOURCE-SHA256SUMS)
read -r digest _ < "$OE_AQUAMARINE_CHECKSUM"
[[ $digest =~ ^[0-9a-f]{64}$ ]]
printf '%s  %s\n' "$digest" "$OE_AQUAMARINE" | sha256sum --check --quiet
/usr/bin/foot --version
/usr/bin/less --version | sed -n '1p'
if [[ -n $(ss -H -ltn 'sport = :13389') ]]; then
    printf '%s\n' 'Unexpected Linux host listener on the lab port.'
    exit 1
fi
lab=$(mktemp -d /tmp/oe-desktop-build.XXXXXXXX)
printf 'PRIVATE_BUILD_DIRECTORY=%s\n' "$lab"
timeout -k 5s 1100s bash experiments/native-rdp/run.sh --build-desktop "$lab"
stat --format='%a %n' "$lab/server" "$lab/capture" "$lab/input"
python3 -IB experiments/native-rdp/desktop.py prepare "$lab"
{
    printf '%s\n' '#!/usr/bin/env bash' 'set -euo pipefail'
    printf 'exec /usr/bin/python3 -IB %q serve %q --private-library %q --library-sha256 %q --profile %q --keyboard-layout %q --resolution %q\n' \
        "$PWD/experiments/native-rdp/desktop.py" "$lab" "$OE_AQUAMARINE" "$digest" "$profile" "$layout" "$resolution"
} > "$lab/connect.sh"
openssl x509 -in "$lab/server.pem" -noout -subject -fingerprint -sha256
openssl x509 -in "$lab/server.pem" -noout -fingerprint -sha1
printf 'REMOTE_LAUNCHER=%s/connect.sh\n' "$lab"
```

Require `DESKTOP_BUILD_STATUS=PASS`, three binaries with mode `500`, and `DESKTOP_SESSION=PREPARED`. Use the preparation within 15 minutes. Read the one-time token with `cat "$lab/token"` in the private Linux terminal before starting the relay. Keep the SHA-256 fingerprint and the certificate Details thumbprint available. If validation or build fails, record the stage and exit code and stop the attempt. The host should report zero listeners on port 13389 before and after the attempt.

## 3. Start the Windows relay and open mstsc

Make the reviewed [relay script](../../experiments/native-rdp/windows-relay.ps1) available on the approved Windows test client. Save the following temporary RDP settings in the same private operator workspace. CredSSP is disabled for this connection file and TLS negotiation remains enabled. Require the deliberate certificate prompt and verify its thumbprint against the host. Limit the connection to one fixed-size display and disable redirection and automatic reconnection.

```powershell
$rdp = Join-Path (Get-Location) 'oe-first-connection.rdp'
@'
full address:s:127.0.0.1:13389
username:s:oe-lab
domain:s:
screen mode id:i:1
desktopwidth:i:1280
desktopheight:i:720
session bpp:i:32
use multimon:i:0
dynamic resolution:i:0
smart sizing:i:0
gatewayusagemethod:i:0
keyboardhook:i:0
enablecredsspsupport:i:0
negotiate security layer:i:1
authentication level:i:2
prompt for credentials:i:1
autoreconnection enabled:i:0
redirectclipboard:i:0
redirectdrives:i:0
drivestoredirect:s:
redirectprinters:i:0
redirectcomports:i:0
redirectsmartcards:i:0
redirectwebauthn:i:0
usbdevicestoredirect:s:
devicestoredirect:s:
audiomode:i:2
audiocapturemode:i:0
'@ | Set-Content -LiteralPath $rdp -Encoding Unicode
```

Prepare both Windows terminals before starting the relay. Replace the launcher path with the exact `REMOTE_LAUNCHER` from the host. The relay waits up to 60 seconds for remote readiness. After the capture, input and RDP workers are ready, it opens Windows loopback port 13389 for one connection and at most 20 seconds. Complete the certificate check and sign-in promptly because the first snapshot has a 45-second admission window starting at capture readiness. The Linux RDP peer has a 150-second limit starting at RDP readiness.

```powershell
$RemoteLauncher = '/tmp/oe-desktop-build.REPLACE/connect.sh'
powershell.exe -NoProfile -File .\windows-relay.ps1 -SshTarget $SshTarget -RemoteLauncher $RemoteLauncher
"WINDOWS_RELAY_EXIT=$LASTEXITCODE"
```

Run promptly in the second PowerShell terminal in the same directory once the relay reports `Ready for one mstsc connection`.

```powershell
mstsc.exe (Join-Path (Get-Location) 'oe-first-connection.rdp') /public
```

Use only the synthetic `oe-lab` username and the one-time token. If Windows requires explicit local-account syntax use `.\oe-lab`. Confirm the SHA-256 fingerprint or the certificate Details thumbprint against the host value using the same algorithm. Continue only on a match. Keep the decision scoped to this attempt and leave credential saving unchecked. Expect `DESKTOP_SESSION=READY`, `WINDOWS_RELAY_STAGE=CLIENT_ACCEPTED`, `TLS_HANDSHAKE_STATUS=SERVER_ESTABLISHED`, `LAB_IDENTITY_STATUS=ACCEPTED`, `DESKTOP_SESSION=CONNECTED`, `RDP_ACTIVATION_STATUS=SERVER_ACTIVE` and `DESKTOP_FIRST_FRAME=SERVER_WRITTEN`. Verify the displayed desktop independently of the server markers. Windows policy may require CredSSP, Remote Credential Guard, a gateway, or certificate trust the lab cannot provide. Stop if policy refuses the connection, the certificate cannot be verified, or the required stages fail. Record the last Linux stage, `DISCONNECT_STATUS` and `SERVER_ERROR_CATEGORY` when present, any `WINDOWS_RELAY_FAILURE_STAGE`, the sanitized Windows error and the relay exit status. Use a fresh preparation for any approved retry.

[Microsoft mstsc command reference](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/mstsc) · [Microsoft RDP settings reference](https://learn.microsoft.com/en-us/azure/virtual-desktop/rdp-properties) · [Microsoft RD Gateway usage modes](https://learn.microsoft.com/en-us/windows/win32/termserv/imsrdpclienttransportsettings-gatewayusagemethod) · [Microsoft Remote Credential Guard policy](https://learn.microsoft.com/en-us/windows/security/identity-protection/remote-credential-guard)

## 4. Verify the desktop and input

- Verify that the displayed terminal contains the `Omarchy Enterprise independent desktop` banner and `oe-lab$` prompt. Check the right and bottom edges for clipping, stale pixels or corruption. Confirm with the Linux operator that their physical desktop did not change.
- Type `printf '%s\n' 'OE-RDP AaZz 123!'` and press Enter. Verify exact output, then use Backspace, arrows and Shift to edit a fresh line. Hold a printable key briefly, release it and verify any repetition stops. Run `sleep 15`, press Ctrl+C and confirm the prompt returns. Check that subsequent letters type unmodified.
- Move the pointer across all four corners and drag a primary-button selection over known terminal text. Observe the selection at the expected location. Test a right or middle button with harmless terminal text only if the active Foot binding gives visible feedback. Record any buttons whose effect you could not verify.
- Run `seq 1 200 | less --mouse`, scroll down and up, then press `q`. Confirm movement in both directions. Exercise horizontal scrolling separately with a horizontal-wheel device and an application that visibly handles it. Record **NOT_TESTED** for any unavailable input. Keep the session idle for 60 seconds, then type another test line and move the pointer. The view and input should resume without a reconnect or blank frame.
- For a supervised disconnect-cleanup check, close mstsc after the above tests, including a separate fresh attempt with a held Shift key or primary button if needed. Observe `DESKTOP_INPUT=RELEASED`. Only exercise input while the isolated terminal is visibly active.

## 5. Disconnect, terminate and clean up

Close the mstsc window while the fullscreen terminal is still running. A clean result includes `DISCONNECT_STATUS=SERVER_COMPLETE`, `DESKTOP_SESSION=DISCONNECTED`, `DESKTOP_INPUT=RELEASED`, `DESKTOP_GRAPHICS=STOPPED`, `DESKTOP_SESSION=TERMINATING`, `DESKTOP_SECRETS=REMOVED`, `DESKTOP_SESSION=TERMINATED` and `WINDOWS_RELAY_STAGE=COMPLETE`. The process exit should be zero. If the relay or server fails, preserve fixed status lines and the last Windows error, let the bounded shutdown complete, and verify cleanup. If `DESKTOP_SECRETS=FAILED` appears, check each secret path locally after the launcher exits. Ctrl+C on the supervised relay is the operator stop for a stuck attempt. A fresh launch should have empty session state and a new token.

Run the following on the Linux terminal used for preparation after the remote attempt has exited. The deletion is limited to the approved, operator-created run directory. Review before deleting if there was a failure.

```bash
ss -H -ltn 'sport = :13389'
test ! -e "$lab/token" && test ! -e "$lab/server.key.pem" && test ! -e "$lab/server.pem"
rm -- "$lab/connect.sh" "$lab/server" "$lab/capture" "$lab/input"
[[ ! -d "$lab/claimed" ]] || rmdir -- "$lab/claimed"
rmdir -- "$lab/prepared" "$lab"
```

If the SSH launcher never claimed the preparation, remove its three private TLS/token files before the directory cleanup. A relay that reached readiness already claimed the preparation, even if mstsc never connected. In that case wait for the remote launcher to exit before inspecting cleanup. On the Windows client close the relay and remove the temporary connection file.

```powershell
Get-NetTCPConnection -LocalPort 13389 -State Listen -ErrorAction SilentlyContinue
Remove-Item -LiteralPath (Join-Path (Get-Location) 'oe-first-connection.rdp')
```

Record Windows build and mstsc version, profile and layout, and an individual status for each row below. Use **PASS_LIVE** for an observed pass, **FAIL** if an attempted check failed, **BLOCKED** for a missing prerequisite or policy refusal, and **NOT_TESTED** for an unattempted check. Keep tokens, raw relay streams and private runtime data out of the acceptance record.

| Check | Evidence to record |
| --- | --- |
| Transport, TLS and activation | Relay accepted one client, operator matched the certificate, identity and activation markers appeared. |
| First desktop image | Visible banner and prompt, correct geometry and clean edges, physical desktop unaffected. |
| Keyboard | Exact fixture output, Backspace and arrows, modifier release, key repeat and stop. |
| Pointer and buttons | Corner motion, primary drag selection, separate results for any other buttons exercised. |
| Vertical and horizontal wheel | Record each axis independently with visible application feedback. |
| Idle and recovery | 60 seconds idle and subsequent visible update and input response over the same connection. |
| Disconnect and cleanup | Clean session markers, released input, stopped graphics, removed secrets, no listener at either endpoint, and relay exit. |

The bitmap desktop defaults to a fixed 1280×720 with up to 10 snapshots per second. Unicode IME, layout negotiation, dynamic resize, retained reconnect, CredSSP/NLA, AD, redirection and hardware encoding have separate acceptance work.

## 6. Optional workspace and layout attempts

After the fullscreen US baseline passes, repeat Steps 2–5 with fresh credentials for each attempt. Set `OE_DESKTOP_PROFILE=workspace` and keep `OE_KEYBOARD_LAYOUT=us` for the first workspace attempt. The profile uses installed Quickshell with Qt Wayland and Qt Quick Controls, Foot and nano. Verify the Hyprland wallpaper and top bar, click **Terminal** and **Editor**, verify that windows tile, and select each by clicking or using Ctrl+Alt+arrow. Verify Ctrl+Alt+F4 closes the focused window and the remaining windows still respond. Ctrl+Alt+Enter launches another terminal and Ctrl+Alt+F2 opens the editor. Save only a disposable note and confirm a fresh session starts without it. Record the bar, wallpaper, each launcher and window management separately.

Use fresh terminal attempts with `OE_KEYBOARD_LAYOUT=it` and then `pl`. Select the corresponding Italian or Polish (Programmers) input on the approved Windows client for each attempt. Check `è` and AltGr+`è` producing `[` in Italian, then AltGr+A and Shift+AltGr+A producing `ą` and `Ą` in Polish. Record the local layout and actual received characters, including what happens after modifier release. A valid Linux XKB result does not establish how mstsc delivers those events.

## 7. Optional fixed 1024×768 attempt

After the fullscreen US baseline passes, repeat Steps 2–5 with fresh credentials, `OE_DESKTOP_RESOLUTION=1024x768`, `OE_DESKTOP_PROFILE=terminal` and `OE_KEYBOARD_LAYOUT=us`. Set `desktopwidth:i:1024` and `desktopheight:i:768` in the temporary Windows connection file. Keep dynamic resolution disabled. Confirm `DESKTOP_RESOLUTION=1024x768` on Linux. Check all four edges and use the pointer to select text near the right and bottom edges. A second window size requires a fresh session. Record this attempt separately from the baseline.
