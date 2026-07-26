import { computed } from 'vue';
import { useRoute } from 'vue-router';

const DEFAULT_PROJECT = 'biao';

function firstQueryValue(value: unknown) {
  if (Array.isArray(value)) return value[0];
  return value;
}

function clean(value: unknown) {
  const text = typeof value === 'string' ? value.trim() : '';
  return text || undefined;
}

export function useControlV2RouteContext() {
  const route = useRoute();

  const project = computed(
    () => clean(firstQueryValue(route.query.project)) || DEFAULT_PROJECT,
  );
  const profileKey = computed(
    () =>
      clean(firstQueryValue(route.query.profile_key)) ||
      clean(firstQueryValue(route.query.profile)) ||
      undefined,
  );

  const queryScopeKey = computed(
    () => `${project.value}:${profileKey.value || 'default'}`,
  );

  return {
    profileKey,
    project,
    queryScopeKey,
    route,
  };
}
