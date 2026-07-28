# Release evidence

This directory contains non-runtime evidence produced while preparing a
VangoAgent Community Source Edition release.

- `COMMUNITY-EXPORT-MANIFEST.json` records the source-tree export manifest for
  this community release candidate.
- `SBOM-PROVENANCE.json` records the source commit, export manifest SHA-256 and
  SBOM file hashes used to approve an official release.

Release evidence is kept separate from runtime configuration and package
metadata so the repository root remains focused on installation and use.
