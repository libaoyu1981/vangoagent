# VangoAgent Community Source Edition

VangoAgent Community Source Edition is available for learning, development,
testing, demo and technical evaluation. It is **not permitted for customer or
commercial production use**. Production use requires a VangoAgent enterprise
project authorization.

This source release contains no enterprise license issuer, license import,
enterprise trust root, customer delivery material, production configuration or
private support ledger. The official Community build is compiled as
non-production and permits at most three enabled Agent Profiles and one
workspace. The official sample catalog contains only `biao`, `crm`, `erp` and
`mall`; choose at most three of them as enabled profiles in `config.yaml`.

Before using this source, read `LICENSE`, `COMMERCIAL-USE.md`, `NOTICE`,
`TRADEMARKS.md`, `SECURITY.md` and `CONTRIBUTING.md`.

## Local evaluation

1. Copy `.env.example` to `.env` and put only your own local evaluation
   credentials there.
2. Review `config.yaml`; it is a non-production example, not a customer
   deployment template.
3. Choose community-safe sample projects and Skills before exposing any agent
   endpoint. Do not use customer data or expose the system as a hosted service.

For enterprise production authorization, deployment or FDE services, contact
VangoAgent through the official website.
