# VangoAgent P0a smoke

Run from `web/`:

```bash
pnpm --filter @vben/web-antd e2e:superagent
```

By default the smoke expects the frontend dev server at `http://127.0.0.1:5999`.
Set `VANGO_E2E_START_SERVER=1` to let Playwright start it, or set
`VANGO_E2E_BASE_URL` to an existing server. Supplying
`VANGO_E2E_ACCESS_TOKEN` seeds the persisted access store; without it, the
baseline accepts a controlled redirect to `/auth/login`.
