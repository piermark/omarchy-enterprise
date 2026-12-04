# Phase 42 · Optional multiuser mode

The existing multiuser broker accepts explicit policy for two, four or eight sessions. It reserves one desktop per owner, subject to the lower of configured capacity and aggregate CPU and memory budgets. Per-session requests carry private synthetic home, runtime, Wayland and audio paths, clipboard scope and resource ceilings. Admission, quota reservation and staged graphics arguments now run under the same lock as session lifecycle transitions. A failed cleanup keeps its slot reserved for retry.

The synthetic contract covers two concurrent owners, budget refusal, independent reconnect, lease revocation and cleanup. Administrative listing and termination use independent synthetic grants. An AD-configured broker requires explicit multiuser enablement and AD policy. Live administration requires its own authorized interface.

Multiuser remains off by default. A supported OS session supervisor must establish runtime ownership, start and stop the authorized user's private compositor and enforce per-user quotas. Authenticated routing and live cross-user isolation are separate gates. The first operator target is two concurrent users. Capacity four and eight require separate live qualification.
