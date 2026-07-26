import { defineConfig } from '@vben/vite-config';
import { loadEnv } from 'vite';

export default defineConfig(async (config) => {
  // 默认走真实 yudao（deploy/yudao，48081）。仅当显式 VITE_YUDAO_MOCK=true 时才启用本地 mock 登录。
  // 原因：mock 登录会写入假 token（tok-alice），而 mode=real 的网关必然拒绝它 → 控制台 /v1 全部 401。
  // 需要脱离 yudao 单跑前端时，在 .env.development.local 里设 VITE_YUDAO_MOCK=true，并把网关切到 mock 模式。
  const env = loadEnv(config?.mode ?? 'development', process.cwd(), 'VITE_');
  const useYudaoMock = env.VITE_YUDAO_MOCK === 'true';
  const localYudaoMockPlugin = {
    name: 'vango-local-yudao-mock',
    apply: 'serve' as const,
    configureServer(server: any) {
      server.middlewares.use((req: any, res: any, next: any) => {
        const url = new URL(req.url || '/', 'http://127.0.0.1');
        const apiPath = url.pathname.replace(/^\/admin-api/, '');
        const send = (data: unknown) => {
          res.statusCode = 200;
          res.setHeader('Content-Type', 'application/json; charset=utf-8');
          res.end(JSON.stringify(data));
        };

        if (apiPath === '/system/auth/login') {
          send({
            code: 0,
            data: {
              accessToken: 'tok-alice',
              expiresTime: Date.now() + 24 * 60 * 60 * 1000,
              refreshToken: 'tok-alice-refresh',
              userId: 1,
            },
          });
          return;
        }

        if (apiPath === '/system/auth/refresh-token') {
          send({
            code: 0,
            data: {
              accessToken: 'tok-alice',
              expiresTime: Date.now() + 24 * 60 * 60 * 1000,
              refreshToken: 'tok-alice-refresh',
              userId: 1,
            },
          });
          return;
        }

        if (apiPath === '/system/auth/logout') {
          send({ code: 0, data: true });
          return;
        }

        if (apiPath === '/system/auth/get-permission-info') {
          send({
            code: 0,
            data: {
              menus: [],
              permissions: ['*'],
              roles: ['admin'],
              user: {
                id: 1,
                nickname: 'Local Dev',
                username: 'local-dev',
              },
            },
          });
          return;
        }

        if (apiPath === '/system/dict-data/simple-list') {
          send({ code: 0, data: [] });
          return;
        }

        if (apiPath === '/system/notify-message/get-unread-count') {
          send({ code: 0, data: 0 });
          return;
        }

        if (apiPath === '/system/tenant/simple-list') {
          send({ code: 0, data: [{ id: 1, name: 'local-dev' }] });
          return;
        }

        if (apiPath === '/system/tenant/get-by-website') {
          send({ code: 0, data: { id: 1, name: 'local-dev' } });
          return;
        }

        if (apiPath === '/system/captcha/get') {
          send({
            code: 0,
            data: {
              repCode: '0000',
              repData: {
                secretKey: 'local-dev',
                token: 'local-dev-captcha',
              },
              repMsg: 'success',
              success: true,
            },
          });
          return;
        }

        if (apiPath === '/system/captcha/check') {
          send({ code: 0, data: { repCode: '0000', repMsg: 'success', success: true } });
          return;
        }

        next();
      });
    },
  };

  return {
    application: {},
    vite: {
      plugins: useYudaoMock ? [localYudaoMockPlugin] : [],
      build: {
        rolldownOptions: {
          output: {
            codeSplitting: {
              minSize: 20 * 1024,
              groups: [
                {
                  name: 'initial-locales',
                  test: /[\\/](?:packages[\\/]locales[\\/]src[\\/]langs[\\/]zh-CN|apps[\\/]web-antd[\\/]src[\\/]locales[\\/]langs[\\/]zh-CN)[\\/]/,
                },
                {
                  name: 'vendor-vue',
                  test: /[\\/]node_modules[\\/](?:@vue|vue|vue-router|pinia|@pinia|@vueuse)[\\/]/,
                },
                {
                  name: 'vendor-antd',
                  test: /[\\/]node_modules[\\/](?:ant-design-vue|@ant-design|@ant-design-icons|dayjs)[\\/]/,
                },
                {
                  name: 'vendor-misc',
                  test: /[\\/]node_modules[\\/](?:@floating-ui|@popperjs|tippy\.js|vue-tippy|nprogress|lodash-es|axios)[\\/]/,
                },
              ],
            },
          },
        },
      },
      server: {
        allowedHosts: true,
        proxy: {
          '/health': {
            changeOrigin: true,
            target: 'http://localhost:8000',
          },
          '/ready': {
            changeOrigin: true,
            target: 'http://localhost:8000',
          },
          '/admin-api': {
            changeOrigin: true,
            rewrite: (path) => path.replace(/^\/admin-api/, ''),
            // vangoagent 专属 yudao（deploy/yudao/，端口 48081）
            target: 'http://localhost:48081/admin-api',
            ws: true,
          },
          // VangoAgent 后端（AI 聊天/会话 SSE）
          '/v1': {
            changeOrigin: true,
            target: 'http://localhost:8000',
            ws: true,
          },
        },
      },
    },
  };
});
