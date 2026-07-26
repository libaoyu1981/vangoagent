# SBOM evidence — Community Source Edition 0.0.1

This directory records the software-component inventories used to prepare the
private Community Source Edition release candidate on 2026-07-26. It contains
no credential, customer deployment data, or production license material.

| File | Scope | SHA-256 |
| --- | --- | --- |
| `python-requirements.txt` | Python lock export, all groups | `be840176256009db18d4ff8cd9c7180a2eaae5e8aecf0ec9c1328b936a023bbc` |
| `python.cdx.json` | Python CycloneDX 1.6 BOM | `8f4b0aa5ed7bde142fb4cb7498d47648d5152212237caaa3169d9eec42191f76` |
| `node.cdx.json` | Web workspace CycloneDX 1.6 BOM | `d10c3096737518ddee7f133c97230531d1c31174531c3bfdf1a50b0009b77d86` |
| `jvm.cdx.json` | Yudao Maven aggregate CycloneDX 1.6 BOM | `96a8a887aafeeb43a1005376269ec2d05d2266e704977803620a2b7016b45dc5` |

## Reproducibility inputs

The SBOMs were generated from these candidate inputs:

| Input | SHA-256 |
| --- | --- |
| `pyproject.toml` | `ded8702a8a370fb398add2fb3b78277262bee61bdbc810f44b214ca8ab6f877d` |
| `uv.lock` | `88a1b7994101a74146c8e39bb80d2789a5b1774bfe3e5c918028e2887b52ea99` |
| `web/pnpm-lock.yaml` | `6de8a130393d9e62625b489afa6dd0df6969e76fceac663999014c0cdf46b6c2` |
| `yudao/ruoyi-vue-pro/pom.xml` | `73f7436298d9894a75cdf9fa9699e1831c95b8f5b5839ee2e1398afb295ac640` |

The Python BOM was produced with `uv export` and `cyclonedx-py`; the Node BOM
with the pnpm-declared Corepack version and `@cyclonedx/cyclonedx-npm`; and the
JVM BOM with `org.cyclonedx:cyclonedx-maven-plugin:2.9.1:makeAggregateBom`.
The Node generator used its documented `--ignore-npm-errors` compatibility
mode because npm does not fully model pnpm workspace symlinks. The resulting
file is still parsed and required to identify itself as CycloneDX by the
release gate.

Before any later public tag, regenerate all inventories from the final commit,
compare their hashes with this record, review `../THIRD-PARTY-NOTICES/`, and
update this file and the release notes.
