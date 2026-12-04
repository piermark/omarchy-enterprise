# Phase 43 · Control Center and packaging

The existing GTK Control Center edits review policy for requested enablement, authentication, AD groups, workstation or multiuser mode, TCP port, bind address and source scopes. It exposes display profiles, hardware policy, automatic resolution, limits, bitrate, frame rate, redirection policy and timeouts. Its read-only certificate status comes from the same private TLS store and SAN policy as the certificate CLI. It shows expiry separately from client trust, identifies readiness blockers in English and Italian, and reports live session administration as unavailable.

The Arch application recipe packages the review CLI, installer desktop entry, GTK modules, Italian message catalog, generic policy templates, manual service examples and operator documentation. The production unit example calls the fail-closed readiness CLI. The laboratory unit example explicitly binds loopback on TCP 13389. The standard production policy defaults to TCP 3389 and requires TLS, NLA and operator approval for any source-scoped firewall setup.

The offline installer can stage a standalone RDP review and preserve the recorded policy when reapplying the same profile. The review CLI can normalize a legacy policy without a write or activation. The existing installer journal records the previous staged state and supports a component-only RDP removal, recovery and rollback. Clean package installation, package upgrade, package removal and recovery on disposable Omarchy still require an operator.

The local Phase 39 engine was preserved. Its binary contains absolute build paths, and its locked source uses a local IronRDP checkout. It is withheld from exported packages. The existing separately pinned engine recipe targets an earlier laboratory build.
