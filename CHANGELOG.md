# Changelog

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
