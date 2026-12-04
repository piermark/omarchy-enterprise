# 18C.4 checkpoint 04 · Session lifecycle

| State | Entry and ownership |
| --- | --- |
| Prepared | The launcher checks an owned mode-0700 directory, three mode-0500 binaries and newly generated owner-only TLS files and token. Preparation has a 15-minute admission window. |
| Starting | An atomic directory claim consumes the preparation. The unprivileged launcher starts the graphics worker and owns both ends of each inherited handoff until transfer. |
| Ready | Private compositor and terminal are mapped at the fixed mode. Capture has obtained a valid snapshot and input has validated the Wayland seat, output and devices. Only then can the protocol namespace start its single-accept loopback pair. |
| Connected | IronRDP checks TLS lab credentials and atomically takes the frame and input endpoints. The server reports activation and first bitmap write separately. |
| Disconnected | The protocol worker checks the Rust peer's completion and signals EOF to both graphical endpoints. The bridge releases held input and the graphics worker reaps its children. |
| Terminated | The launcher removes temporary scratch and the token, certificate and key. Failure and timeout unwind the same ownership scopes. The claim prevents reuse. The operator removes the private build directory after checking it. |

Startup waits at most 35 seconds for both graphical workers. Frame admission has a separate 45-second budget from first capture. The Windows relay opens for 20 seconds after receiving private transport readiness. The IronRDP connection has a 150-second limit. RDP and graphics use separate private namespaces with parent-death handling. The graphics worker also validates that the Wayland socket has stopped accepting connections.

Fourteen offline cases passed for directory ownership, one-time claim and refusal during an existing launch, expiry, partial certificate failure, endpoint readiness, private namespace arguments, partial duplex writes, transport deadline, coordinated endpoint closure and rollback of launch resources after failure. Graphics and protocol child execution require an authorized reference host.

Same-session reconnection stays disabled in the live design. A second attempt needs a fresh launch, token and graphics state. The offline session model already checks owner, identifier and attachment generation. A future broker must hold the compositor separately from the transport, invalidate and release the old input lease, reauthorize the same principal, issue a new attachment generation and deliver a complete initial snapshot. It needs a short disconnect TTL and an administrator termination path before retaining any sessions.
