# First supervised native RDP connection

This procedure is for an approved Omarchy reference host and one approved Windows client. Use the Phase 18C.6.4 checkout, a freshly rebuilt integrated bundle, the existing Windows security policy and a supervisor at each endpoint. The reference session accepted the approved source and ended before any observed application authentication decision. The initiating failure is undetermined. Successful mstsc acceptance remains **PENDING**. Record an unmet prerequisite as **BLOCKED**. [Phase 18C.6.4 compatibility review](PHASE_18C64_MSTSC_COMPATIBILITY.md)

## 1. Verify the checkout and select the integrated build

On Omarchy, open an unprivileged Bash terminal at the development checkout.

```bash
set -euo pipefail
umask 077
oe_checkout=$PWD
read -r -p 'Approved absolute private Aquamarine library path: ' oe_library
read -r -p 'Approved absolute private library checksum file: ' oe_checksum
[[ $oe_library == /* && $oe_checksum == /* ]]
test "$(git branch --show-current)" = development/0.6.0
sha256sum --check --quiet SOURCE-SHA256SUMS
(cd experiments/native-rdp && sha256sum --check --quiet SOURCE-SHA256SUMS)
sha256sum --check --quiet "$oe_checksum"
read -r oe_digest _ < "$oe_checksum"
[[ $oe_digest =~ ^[0-9a-f]{64}$ ]]
timeout -k 5s 90s python3 -B -m unittest discover -s tests -q </dev/null
timeout -k 5s 180s python3 -B -m unittest discover -s experiments/native-rdp -v </dev/null
```

Build a new integrated bundle for the Rust TLS configuration and diagnostic changes. The build stages server, capture and input together. Use the checksum-verified private Aquamarine library and the Python launchers from this checkout.

```bash
read -r -p 'Absolute bin directory of the existing Rust 1.94.1 toolchain: ' oe_rust_bin
[[ $oe_rust_bin == /* ]]
export PATH="$oe_rust_bin:$PATH"
oe_build=$(mktemp -d /tmp/oe-native-build.XXXXXXXX)
timeout -k 5s 1100s bash experiments/native-rdp/run.sh --build-desktop "$oe_build" </dev/null
[[ $oe_build == /* ]]
stat --format='%a %n' "$oe_build/server" "$oe_build/capture" "$oe_build/input"
```

Require `DESKTOP_BUILD_STATUS=PASS` and passing Rust example tests including `hybrid_negotiation_requires_credssp_on_the_wire`, `connector_diagnostics_report_only_known_categories` and `desktop_capture_eof_stops_updates_and_cannot_report_normal_shutdown`. Check for three owned mode-0500 executables. The build entry point checks the pinned IronRDP revision and Cargo lockfile. Stop at a failed build or a blocked prerequisite.

## 2. Confirm both endpoints and validate the profile

In Windows Command Prompt, run `ipconfig` to confirm the approved client's IPv4 address, then `echo %COMPUTERNAME%` to obtain its computer-name field for the workgroup credential. Confirm the IPv4 source address the Omarchy host will see. Select the Omarchy address from an up interface. Obtain approval for the specific endpoints and this trial before entering these values. The pinned upstream workgroup test required a matching computer-name field in the NTLMv2 proof. [Pinned workgroup domain fix](https://github.com/Devolutions/IronRDP/commit/bc64e60220bf0479e91fa24e3d4e1e9521d84182)

```bash
ip -brief -4 address show up
read -r -p 'Approved Omarchy bind IPv4: ' oe_bind
read -r -p 'Approved Windows source IPv4: ' oe_client
read -r -p 'Approved Windows COMPUTERNAME: ' oe_credential_domain
oe_direct=(
  --build "$oe_build"
  --bind-ip "$oe_bind"
  --client-ip "$oe_client"
  --port 13389
  --profile terminal
  --resolution 1280x720
  --keyboard-layout us
  --private-library "$oe_library"
  --library-sha256 "$oe_digest"
  --credential-domain "$oe_credential_domain"
)
python3 -IB experiments/native-rdp/direct.py validate "${oe_direct[@]}"
ip -4 route get "$oe_client" from "$oe_bind"
oe_before=$(ss -H -ltn 'sport = :13389')
test -z "$oe_before"
oe_scratch_before=$(find /tmp -maxdepth 1 -uid "$EUID" -type d -name 'oe-desktop-*' -printf '%f\n' | sort)
```

The launcher reports `DIRECT_SERVER=IP:13389`. Confirm that exact endpoint with the Windows operator. The route and empty listener checks are passive. A TCP probe from the approved client during admission would consume the trial.

## 3. Prepare a fresh laboratory credential and certificate

```bash
oe_session=$(mktemp -d /tmp/oe-native-session.XXXXXXXX)
printf 'DIRECT_SESSION_DIRECTORY=%s\n' "$oe_session"
python3 -IB experiments/native-rdp/direct.py prepare "$oe_session" "${oe_direct[@]}"
python3 -IB experiments/native-rdp/direct.py inspect "$oe_session"
openssl verify -check_ss_sig -purpose sslserver -verify_ip "$oe_bind" \
  -no-CApath -no-CAstore -CAfile "$oe_session/server.pem" "$oe_session/server.pem"
openssl x509 -in "$oe_session/server.pem" -noout -dates -ext subjectAltName -fingerprint -sha256
```

Record the SHA-256 fingerprint and exact IP using the approved operator channel. This checks the local certificate. Step 5 requires verification of the certificate presented by the live peer. The certificate is self-signed and expires after one day. The preparation can start within 15 minutes. Use the private channel to make the password available when the peer verification gate is satisfied. In an unrecorded local terminal read it as follows.

```bash
cat "$oe_session/token" >/dev/tty
printf '\n' >/dev/tty
```

Keep it out of command arguments, screenshots, saved RDP files and transcripts. The username is `CLIENT-COMPUTER\oe-lab`, where `CLIENT-COMPUTER` is the computer name entered in Step 2. Use the generated password exclusively for this synthetic lab account.

## 4. Start the supervised listener

Have the Windows operator open the standard Remote Desktop Connection UI before starting. Press Win+R, enter `mstsc.exe /public` and press Enter. Under **Show Options**, use a single display and switch off clipboard, printer, drive and other device redirection under **Local Resources**. Use the existing approved security settings. A direct trial uses no RD Gateway or Windows relay. Proceed only in a lab client context where mstsc can verify the peer before it can delegate credentials and where no saved or Windows sign-in credentials can be supplied automatically. If that cannot be established, or policy prevents direct addressing, record **BLOCKED**. Public mode disables password caching during this session. Windows CredSSP can still obtain default or stored credentials when the caller provides none. [Microsoft mstsc command](https://learn.microsoft.com/windows-server/administration/windows-commands/mstsc) · [Microsoft CredSSP client behavior](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-cssp/0b458a93-de59-44af-82f1-ebedb585f5c6)

When both operators are present, run this in the foreground on Omarchy.

```bash
cd "$oe_checkout"
date -u +%FT%TZ
python3 -IB experiments/native-rdp/direct.py start "$oe_session" --authorize-direct-rdp
```

On the terminal profile, expect the following records in order. The intermediate render-node checks also report DRM discovery, GPU rendering, pixel validation and cleanup.

| Checkpoint | Expected records |
| --- | --- |
| Start and boundary | `DIRECT_STATE=STARTING`, `DIRECT_CONFIG=VALIDATED`, `DESKTOP_STAGE=GRAPHICS_STARTUP`, JSON `gpu_discovery_view` and `isolation` with `PASS`, then `DESKTOP_GRAPHICS=BOUNDARY_VERIFIED` |
| Render-node and resource budget | JSON `render_node_build` with `PASS`, `DRM_DISCOVERY_STATUS=PASS`, `PIXEL_VALIDATION_STATUS=PASS`, `CLEANUP_STATUS=PASS`, then `DESKTOP_SHM_REQUIRED_BYTES=3686400` |
| Private compositor | `DESKTOP_STAGE=COMPOSITOR_STARTUP`, JSON `private_aquamarine_resolution` and `renderer` with `PASS`, then `DESKTOP_STAGE=COMPOSITOR_READY` |
| Terminal | `DESKTOP_STAGE=TERMINAL_CONFIG`, `DESKTOP_STAGE=TERMINAL_MAP`, JSON `desktop_application_readiness` with `terminal` and `READY`, then `DESKTOP_STAGE=TERMINAL_MAPPED` |
| Graphics endpoints | `DESKTOP_CAPTURE=INITIALIZED,<ms>`, `DESKTOP_CAPTURE=FIRST_SNAPSHOT,<ms>`, `DESKTOP_ENDPOINT=CAPTURE_READY` and `DESKTOP_ENDPOINT=INPUT_READY`, then `DESKTOP_STAGE=CAPTURE_AND_INPUT_READY`. The individual launch and readiness messages can interleave. |
| RDP admission | `DESKTOP_STAGE=RDP_SETUP`, `DESKTOP_PROTOCOL=CONFIGURED,<ms>`, `DIRECT_PROTOCOL=CONFIGURED_FOR_TLS_AND_CREDSSP`, then `DIRECT_LISTENER=OPEN`. These records cover local TLS and CredSSP configuration. |
| Approved TCP connection | `DIRECT_LISTENER=CLOSED`, `DIRECT_STATE=ATTACHED`, `DIRECT_ADMISSION=SOURCE_APPROVED` and `DIRECT_TRANSPORT=ACCEPTED,<ms>` |

Begin the Windows connection after `DIRECT_LISTENER=OPEN`. Open time is at most 30 seconds. The listener closes as soon as the approved client attaches. A separate terminal can inspect the preparation with `python3 -IB experiments/native-rdp/direct.py inspect "$oe_session"`, using the exact session directory printed in Step 3. If startup exits before admission, record the last stage and failure, verify cleanup in Step 7 and use a new Step 3 preparation for any approved retry.

Include the fixed `desktop_*_exit` JSON records. They report the exit code, signal, any cleanup action and elapsed monotonic time. `DESKTOP_APP_DIAGNOSTIC=terminal,<bytes>,<state>` gives only a capped stderr byte count. The launcher discards the application stderr contents.

## 5. Connect and verify the peer

1. In mstsc **Computer**, enter the exact `DIRECT_SERVER` value as `approved-bind-IP:13389`. Click **Connect** once.
2. Before supplying the password, verify that the peer certificate is for the approved IP and matches the SHA-256 fingerprint from Step 3 on this connection. The existing policy must permit the verified connection. If the certificate viewer supports DER export, export the presented leaf to a fresh private file and run `certutil -hashfile "%TEMP%\oe-native-lab.cer" SHA256` in Windows Command Prompt. Remove the exported certificate after comparing. If a password prompt comes first, SHA-256 comparison is unavailable, the certificate mismatches, or verification requires a trust change or warning override, cancel and record **BLOCKED**. A local copy of the certificate or a separate probe does not verify the peer of the mstsc connection.
3. After successful peer verification, enter `CLIENT-COMPUTER\oe-lab` and the one-time password with credential saving off. The pinned Linux server can accept bare NTLM inside CredSSP. If the client requires SPNEGO wrapping, Kerberos, Remote Credential Guard or another unsupported mechanism, or its policy disallows laboratory NTLM, record the authentication path as **BLOCKED**. [Pinned acceptor](https://github.com/Devolutions/IronRDP/blob/bc64e60220bf0479e91fa24e3d4e1e9521d84182/crates/ironrdp-acceptor/src/credssp.rs)
4. Require the host's `AUTHENTICATION_STATUS=DECISION_REACHED`, `LAB_IDENTITY_STATUS=ACCEPTED`, `DESKTOP_SESSION=BOUND`, `RDP_ACTIVATION_STATUS=SERVER_ACTIVE`, `DESKTOP_CAPTURE=FIRST_CREDIT,<ms>` and `DESKTOP_FIRST_FRAME=SERVER_WRITTEN`. Verify the desktop also appears in mstsc. If the connection ends before the first frame, record `DESKTOP_PROTOCOL_EXIT`, `SERVER_ERROR_CATEGORY`, `DIRECT_TRANSPORT_EXIT`, and the relay, capture and worker exit records. For failure during local protocol setup, also record `DESKTOP_PROTOCOL_SETUP` if present. Then finish cleanup. [Diagnostic record meanings](PHASE_18C64_MSTSC_COMPATIBILITY.md#diagnostic-records)

## 6. Confirm the visible independent desktop and operate it

1. Verify the private Foot terminal shows `Omarchy Enterprise independent desktop`, the `oe-lab$` prompt and the expected 1280×720 desktop. Confirm the reference host's physical desktop is separate. Use only synthetic text and files.
2. Type `printf '%s\n' 'Windows direct RDP'` and verify the output. Test Shift, Ctrl+A, arrows, Backspace and hold/release of a printable key. After releasing it, verify input stops repeating.
3. Move the pointer across the window, click and drag to select synthetic text, then create scrollback with `seq 1 200` and test the vertical wheel. Use a client with extra buttons and a responsive lab application for any extra button checks. The optional workspace profile allows independent application focus and launch checks. Mark horizontal wheel delivery **BLOCKED** at this pin. [Pinned input limitation](PHASE_18C6_INPUT.md)
4. Leave the client idle for 60 seconds and type a fresh command. Verify a new visible response. The whole attachment is limited to 110 seconds. Begin the dwell promptly and complete any extended input checks during a separate preparation.
5. Close the mstsc window or use its **Disconnect** action after the dwell. Allow the foreground command to exit. Normal acceptance requires the full desktop frame and clean protocol, input and graphics shutdown records.

## 7. Stop and verify cleanup

If the foreground process is still waiting, press Ctrl+C in that terminal. You can also use `stop` from another terminal with the exact private path. Run these checks on Omarchy after the foreground process ends.

```bash
python3 -IB experiments/native-rdp/direct.py stop "$oe_session"
python3 -IB experiments/native-rdp/direct.py inspect "$oe_session"
oe_after=$(ss -H -ltn 'sport = :13389')
test -z "$oe_after"
oe_scratch_after=$(find /tmp -maxdepth 1 -uid "$EUID" -type d -name 'oe-desktop-*' -printf '%f\n' | sort)
test "$oe_scratch_before" = "$oe_scratch_after"
for oe_file in token server.pem server.key.pem; do
  test ! -e "$oe_session/$oe_file"
done
find "$oe_session" -maxdepth 1 -type f -printf '%f\n'
```

Expect `DESKTOP_PROTOCOL_EXIT=NORMAL_SHUTDOWN,FIRST_FRAME_WRITTEN,NONE,<ms>`, `DISCONNECT_STATUS=SERVER_COMPLETE`, `DIRECT_TRANSPORT_EXIT=DRAINED,<ms>`, `DESKTOP_PROTOCOL_CHANNELS=SHUTDOWN_REQUESTED`, `DESKTOP_CAPTURE_EXIT=CHANNEL_CLOSED,<ms>`, `DESKTOP_INPUT=RELEASED`, `DESKTOP_GRAPHICS=STOPPED`, `DIRECT_WORKERS=REAPED`, `DIRECT_SESSION_RESULT=NORMAL_SHUTDOWN,<ms>`, `DIRECT_SECRETS=REMOVED` and `DIRECT_STATE=COMPLETE`. Channel cleanup can also succeed after an incomplete connection. An operator cancellation is recorded as `STOPPED`. For `FAILED` or `INTERRUPTED`, retain the fixed records and verify that the corresponding private worker processes and graphics scratch directory are gone. Compare scratch inventories with other lab launches paused. After credential removal and cleanup verification, the only ordinary files in the direct session directory are `config.json` and `state.json`. These may be removed along with the empty `stop-requested` marker directory when the evidence is recorded.

Record the Windows version, selected profile, certificate verification, authentication, desktop image, keyboard and mouse, idle dwell, disconnect and cleanup separately. Use **PASS_LIVE** only for the stages actually observed, **FAIL** for a stage that was exercised and failed, **BLOCKED** for unmet prerequisites or policy, and **NOT_TESTED** for a stage never exercised. Repeat optional profiles with a fresh private session only after the baseline succeeds.

## Windows diagnostic records

Record the Windows build from `winver`, the mstsc file version, UTC start and end times, and the exact dialog error and extended error codes if shown. Record the last visible step, such as a certificate prompt, a Windows Security prompt, or an active desktop. Share only redacted error text and the event timestamps and IDs from the existing RDP client Operational log. The System log may contain Schannel events for the same interval. Correlate with the single host TCP admission, and keep later reconnect or timeout events separate when the association is uncertain. [Microsoft RDP client log name](https://learn.microsoft.com/en-us/troubleshoot/azure/virtual-machines/windows/iaas-logs) · [Microsoft Schannel event reference](https://learn.microsoft.com/en-us/windows-server/security/tls/tls-registry-settings)

In PowerShell, set the start time just before the single connection attempt.

```powershell
$oeStart = Get-Date
(Get-Item "$env:SystemRoot\System32\mstsc.exe").VersionInfo.FileVersion
$oeStart.ToUniversalTime().ToString("o")
```

After the result, run the following in the same PowerShell window. If either log is unavailable, record that fact and continue with the dialog and Linux evidence. Keep existing logging and Windows policy in effect. [Microsoft Get-WinEvent filters](https://learn.microsoft.com/en-us/powershell/scripting/samples/creating-get-winevent-queries-with-filterhashtable)

```powershell
$oeEnd = Get-Date
$oeEnd.ToUniversalTime().ToString("o")
$oeRdp = @{
    LogName = 'Microsoft-Windows-TerminalServices-RDPClient/Operational'
    StartTime = $oeStart
    EndTime = $oeEnd
}
$oeTls = @{
    LogName = 'System'
    ProviderName = 'Schannel'
    StartTime = $oeStart
    EndTime = $oeEnd
}
Get-WinEvent -FilterHashtable $oeRdp -MaxEvents 20 | Select-Object TimeCreated, Id, LevelDisplayName
Get-WinEvent -FilterHashtable $oeTls -MaxEvents 20 | Select-Object TimeCreated, Id, LevelDisplayName
```
