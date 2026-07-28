# Community release metadata

Run these commands in a clean candidate tree immediately before creating a
release tag. Generated dependency directories such as `.venv`, `node_modules`
and Maven `target/` must not be committed.

## Required SBOMs

```text
# Python (requires uv and cyclonedx-bom)
uv export --all-groups --format requirements-txt --output-file sbom/python-requirements.txt
uvx --from cyclonedx-bom cyclonedx-py requirements sbom/python-requirements.txt --of JSON --output-file sbom/python.cdx.json

  # Node.js (requires Corepack and the pnpm version declared by web/package.json)
  cd web
  corepack pnpm install --frozen-lockfile --ignore-scripts
  corepack pnpm -r run --if-present stub
  corepack pnpm run build:agent-web
  corepack pnpm dlx @cyclonedx/cyclonedx-npm --ignore-npm-errors --output-reproducible --gather-license-texts --of JSON --output-file ../sbom/node.cdx.json
cd ..

# JVM (requires Maven and JDK 17 or newer)
cd yudao/ruoyi-vue-pro
mvn -DskipTests -Dcyclonedx.skipAttach=true org.cyclonedx:cyclonedx-maven-plugin:2.9.1:makeAggregateBom
copy target/bom.json ../../sbom/jvm.cdx.json
cd ../..
```

The release owner and independent reviewer must then compare the SBOMs with
`THIRD-PARTY-NOTICES/`, write provenance with
`python tools/community_release/write_sbom_provenance.py --candidate . --generator release-owner-reviewed-sbom`,
run `python tools/release/verify_public_tree.py . --require-release-metadata`,
record the source commit and SHA-256 values in the GitHub release notes, and
only then publish the release.
