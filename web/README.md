# VangoAgent Web Console

This directory contains the Vue/Vben management-console source for the
VangoAgent Community Source Edition. It is intended for local learning,
development and non-production evaluation.

## Build the frontend

Run these commands from the repository root after installing Node.js 24 and
enabling Corepack:

```powershell
corepack enable
Set-Location web
corepack pnpm install --frozen-lockfile --ignore-scripts
corepack pnpm -r run --if-present stub
corepack pnpm run build:agent-web
Set-Location ..
```

The build output verifies the frontend source can be compiled. It does not
start a complete Web, Java, database and Agent deployment. For the supported
local Agent API path, environment variables and integration boundary, see the
[repository README](../README.md).

## Attribution

The console integrates upstream Vue/Vben and Yudao-derived sources. Their
license texts are preserved in [`../THIRD-PARTY-NOTICES/`](../THIRD-PARTY-NOTICES/).
The VangoAgent Community Source Edition license and use boundary are described
in [`../LICENSE`](../LICENSE) and [`../COMMERCIAL-USE.md`](../COMMERCIAL-USE.md).
