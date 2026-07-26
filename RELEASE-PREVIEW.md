# VangoAgent Community Source Edition 0.0.1 — private release preview

## Status

This is a private, pre-publication source candidate for
`github.com/libaoyu1981/vangoagent`. It is not a public release, has no public
tag, and must not be used for production. The repository is intentionally kept
private until the release owner changes its visibility and completes the final
publish checklist.

## Community boundaries

- Non-production learning, development, testing and demonstration only.
- Production or commercial use requires a separately purchased enterprise
  project authorization.
- The official Community Agent catalog contains only `biao`, `crm`, `erp` and
  `mall`; its default enabled set is `biao`, `crm`, `erp`, and no more than
  three may be enabled at once.
- Enterprise license issuance, license files, signing keys, customer requests,
  production deployment material, commercial-case workflows and trial-application
  workflows are excluded from this tree.

## Included release material

- Formal legal documents: `LICENSE`, `NOTICE`, `COMMERCIAL-USE.md`,
  `TRADEMARKS.md`, `SECURITY.md`, and `CONTRIBUTING.md`.
- Vulnerability-report contact: `license-authority@vangosoft.com`.
- Third-party notice texts in `THIRD-PARTY-NOTICES/`.
- Python, Node.js and JVM SBOM evidence in `sbom/`; see `sbom/README.md`.
- Community source-tree export provenance in
  `release/COMMUNITY-EXPORT-MANIFEST.json`.
- A GitHub Actions public-tree, Python, Web and JVM build gate in
  `.github/workflows/community-release-gate.yml`.

## Verified before private import

| Check | Result |
| --- | --- |
| Community, release-tool and license regression tests | 48 passed |
| Candidate Python community runtime tests | 4 passed |
| Community Docker Compose configuration | passed, loopback-only port binding |
| Web locked install, stub generation and production build | passed |
| Web source equivalence between successful build candidate and this tree | 3,759 files, 0 differences |
| Yudao community Maven build: `mvn -q -DskipTests package` | passed |
| Public-tree release gate with SBOM requirement | passed |

## Final publication checklist

1. Independently re-run `python tools/release/verify_public_tree.py . --require-release-metadata`.
2. Re-run the GitHub Actions workflow on the private repository and review all
   four jobs.
3. Regenerate and review SBOMs if any lockfile or Maven descriptor changes.
4. Confirm the legal documents have not changed, then create an approved release
   tag and release notes.
5. Only after these checks and release-owner approval, change the repository to
   public. Do not expose an enterprise build, production image, or a license
   authority repository together with this source tree.
