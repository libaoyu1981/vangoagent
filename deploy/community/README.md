# Community local deployment

`compose.community.yml` starts only the Python Agent API for local,
non-production evaluation. It binds to `127.0.0.1:18000`; it is not a Web,
Java or database all-in-one deployment, and it must not be exposed publicly.

From the repository root, first copy `.env.example` to `.env`, set a high
entropy `VANGO_COMMUNITY_BOOTSTRAP_TOKEN`, and set `GLM_API_KEY`. Then run:

```powershell
docker compose --env-file .env -f deploy/community/compose.community.yml config
docker compose --env-file .env -f deploy/community/compose.community.yml up --build
```

In another terminal, verify the service:

```powershell
Invoke-RestMethod http://127.0.0.1:18000/health
Invoke-RestMethod http://127.0.0.1:18000/ready
Invoke-RestMethod http://127.0.0.1:18000/v1/license/status
```

Stop it with:

```powershell
docker compose --env-file .env -f deploy/community/compose.community.yml down
```

See the [repository README](../../README.md) for the non-Docker quick start,
authenticated chat smoke test, component builds and community-use boundary.
