import type { App } from 'vue';
import type { RouteLocationNormalized, Router } from 'vue-router';

let setupPromise: Promise<void> | undefined;

const FORM_CREATE_ROUTE_PREFIXES = ['/bpm', '/infra/build'];

function routeNeedsFormCreate(to: RouteLocationNormalized) {
  const routePaths = [to.path, ...to.matched.map((record) => record.path)];

  return routePaths.some((path) =>
    FORM_CREATE_ROUTE_PREFIXES.some(
      (prefix) => path === prefix || path.startsWith(`${prefix}/`),
    ),
  );
}

async function ensureFormCreate(app: App) {
  if (!setupPromise) {
    setupPromise = import('./index')
      .then(({ setupFormCreate }) => {
        setupFormCreate(app);
      })
      .catch((error) => {
        setupPromise = undefined;
        throw error;
      });
  }

  await setupPromise;
}

function setupLazyFormCreate(app: App, router: Router) {
  router.beforeEach(async (to) => {
    if (routeNeedsFormCreate(to)) {
      await ensureFormCreate(app);
    }

    return true;
  });
}

export { ensureFormCreate, setupLazyFormCreate };
