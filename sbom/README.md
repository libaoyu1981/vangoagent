# Software bill of materials

Official VangoAgent Community Source Edition releases place the reviewed
CycloneDX SBOMs in this directory:

- `python.cdx.json`
- `node.cdx.json`
- `jvm.cdx.json`

The matching hashes and source provenance are recorded in
`release/SBOM-PROVENANCE.json`. A review candidate may contain only this
placeholder until its release owner generates and reviews the SBOMs; it is not
an official release until `tools/release/verify_public_tree.py
--require-release-metadata` passes.
