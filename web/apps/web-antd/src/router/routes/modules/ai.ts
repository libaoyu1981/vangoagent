import type { RouteRecordRaw } from 'vue-router';

const routes: RouteRecordRaw[] = [
  {
    path: '/ai',
    name: 'Ai',
    meta: {
      title: 'Ai',
      hideInMenu: true,
    },
    children: [
      {
        path: 'image/square',
        component: () => import('#/views/ai/image/square/index.vue'),
        name: 'AiImageSquare',
        meta: {
          noCache: true,
          hidden: true,
          canTo: true,
          title: '绘图作品',
          activePath: '/ai/image',
        },
      },
      {
        path: String.raw`workflow/create/:id(\d+)/:type(update|create)`,
        component: () => import('#/views/ai/workflow/form/index.vue'),
        name: 'AiWorkflowCreate',
        meta: {
          noCache: true,
          hidden: true,
          canTo: true,
          title: '设计 AI 工作流',
          activePath: '/ai/workflow',
        },
      },
      {
        path: 'console/workflow/:type/:id',
        component: () => import('#/views/ai/workflow/form/index.vue'),
        name: 'AiWorkflowUpdate',
        meta: {
          noCache: true,
          hidden: true,
          canTo: true,
          title: '设计 AI 工作流',
          activePath: '/ai/workflow',
        },
      },
    ],
  },
];

export default routes;
