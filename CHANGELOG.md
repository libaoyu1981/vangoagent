# Changelog

## 0.0.2 - 2026-07-28

### Community Source Edition remediation

- Restored strict Workspace authority propagation for Community chat, session,
  feedback, search and conversation HTTP paths, with targeted HTTP contracts.
- Aligned the canonical Community status endpoint at `/v1/license/status` and
  retained `/v1/edition/status` as a deprecated read-only compatibility alias.
- Restricted the public Python test surface to `tests/community/`, added a
  runtime startup/auth/status smoke gate, and pruned local build artifacts from
  the public-tree release projection without weakening content checks.
- Rewrote the generated Community README and Web/deployment notes around a
  verified new-user API path, component builds and explicit local boundaries.

### Release status

- `v0.0.1` remains the first public Community release and is not moved.
- `0.0.2` is the next release candidate version; public synchronization, tag,
  GitHub Release and mirror publication require fresh approval after all gates
  and review evidence are complete.

## 0.0.1 - 2026-07-25

### Product authorization

- Introduced the controlled Enterprise License baseline for the Java and Python
  runtimes, including a shared production public-key trust root.
- Made every `purpose=production` deployment fail closed without a valid,
  correctly bound Enterprise License, regardless of a mistaken `off` or
  `shadow` enforcement setting.

### Release controls

- Added the first locally signed-release workflow: immutable image digests,
  SBOM and provenance attestations, a detached release manifest, and tested
  local registry backup and recovery procedures.

This is the first controlled product release. It is intentionally local-only;
the `v0.0.1` tag is not pushed automatically.
