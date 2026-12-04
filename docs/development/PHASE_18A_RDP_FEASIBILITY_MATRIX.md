# Phase 18A feasibility matrix

“Unverified” means the reviewed evidence did not establish the capability in that product. Protocol primitives require integration and end-to-end testing.

| Capability | hypr-rdp v0.1.9 | IronRDP | Waydesk | WayShare |
| --- | --- | --- | --- | --- |
| Wayland display and input | Native Hyprland, wlr/ext capture options | Embedding boundary | Per-account Wayland desktops on listed compositors | Shares a Hyprland desktop |
| Virtual output | In the running Hyprland instance | Display backend responsibility | Documented headless desktop per login | Monitor sharing documented |
| Graphics | H.264 AVC420, experimental AVC444, ClearCodec option, VA-API/software | EGFX PDUs and codec primitives, server encoders with distinct feature sets | H.264, GPU encoding advertised | H.264 and Planar documented |
| Security and NLA | TLS, configured NTLM credentials, optional PAM over TLS without NLA | TLS and CredSSP sequences, acceptor backend limits apply | AD NLA unverified | Certificate and configured password documented, AD NLA unverified |
| PAM | Desktop user's login in separate TLS mode | Application/provider responsibility | Inspect service/session stack before acceptance | Unverified |
| Concurrent clients/users | Configured authenticated connection replaces previous connection | Connection handling primitives | Persistent separate desktops advertised | Concurrent separate users unverified |
| Attachment and reconnect | Existing compositor attachment, broker unverified | Application owns session identity and resume | Reconnect to existing account desktop advertised | Existing compositor sharing |
| Clipboard | Text/images and optional FUSE-assisted file clipboard | CLIPRDR | Verify client/build behavior | Verify RDP formats separately from Apple mode |
| Audio | PipeWire playback forwarding | RDPSND channel | Audio in server manifest | Verify RDP behavior separately |
| File transfer | Bidirectional clipboard file transfer documented | Channel and format primitives | Unverified | Unverified |
| Drive/printer redirection | Unverified | RDPDR primitive coverage varies, server device workflow unverified | Unverified | Unverified |
| Windows mstsc | TLS/PAM caveats documented, local interop untested | Protocol implementation, backend/client dependent | Standard client claim requires a pinned build test | Upstream client guide names mstsc, local interop untested |

Source basis [hypr-rdp v0.1.9](https://github.com/MuNeNiCK/hypr-rdp/tree/v0.1.9), [IronRDP](https://github.com/Devolutions/IronRDP), [Waydesk](https://github.com/zhoorta/waydesk), [WayShare](https://github.com/wesleygrimes/wayshare).

Qualification requires separate tests for certificate validation, required NLA, denied access, reconnect after disconnect and concurrent Unix users. Test clipboard and redirection in each direction, disabled-policy behavior, queue/drive semantics, mixed DPI, display resize, latency, audio routing, and local/remote coexistence. For an enterprise profile, keep redirection opt-in and hold inbound RDP until the authenticated session boundary is independently reviewed.
