import { initPreferences, updatePreferences } from '@vben/preferences';
import { unmountGlobalLoading } from '@vben/utils';

import { bootstrap } from './bootstrap';
import {
  overridesPreferences,
  preferencesExtension,
  VANGOAGENT_LOGO,
} from './preferences';

function installBrowserDiagnosticFilters() {
  const resizeObserverLoopMessages = new Set([
    'ResizeObserver loop completed with undelivered notifications.',
    'ResizeObserver loop limit exceeded',
  ]);

  window.addEventListener(
    'error',
    (event) => {
      const message = String(event.message || event.error?.message || '');
      if (!resizeObserverLoopMessages.has(message)) {
        return;
      }
      event.preventDefault();
      event.stopImmediatePropagation();
    },
    true,
  );
}

/**
 * 应用初始化完成之后再进行页面加载渲染
 */
async function initApplication() {
  installBrowserDiagnosticFilters();

  // name用于指定项目唯一标识
  // 用于区分不同项目的偏好设置以及存储数据的key前缀以及其他一些需要隔离的数据
  const env = import.meta.env.PROD ? 'prod' : 'dev';
  const appVersion = import.meta.env.VITE_APP_VERSION;
  document.documentElement.dataset.vangoAppVersion = appVersion;
  const namespace = `${import.meta.env.VITE_APP_NAMESPACE}-${appVersion}-${env}`;

  // app偏好设置初始化
  await initPreferences({
    extension: preferencesExtension,
    namespace,
    overrides: overridesPreferences,
  });

  // 产品名称属于发布配置，不允许旧版本缓存覆盖正式品牌。
  updatePreferences({
    app: { name: import.meta.env.VITE_APP_TITLE },
    copyright: { companyName: import.meta.env.VITE_APP_TITLE },
    logo: {
      source: VANGOAGENT_LOGO,
      sourceDark: VANGOAGENT_LOGO,
    },
  });

  // 启动应用并挂载
  // vue应用主要逻辑及视图
  await bootstrap(namespace);

  // 移除并销毁loading
  unmountGlobalLoading();
}

initApplication();
