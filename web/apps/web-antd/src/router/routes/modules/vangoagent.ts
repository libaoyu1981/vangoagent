import type { RouteRecordRaw } from 'vue-router';

/**
 * VangoAgent 菜单（Phase 0 脱壳后为纯跳转壳）：
 * - meta.openInNewWindow → 菜单点击直接 window.open 新浏览器 Tab（use-navigation.ts），
 *   当前管理壳内不发生导航、不新增框架内页签；
 * - redirect → 新 Tab 落地 /vangoagent/x 后立刻跳全屏裸路由 /agent/x（core.ts），
 *   同时让旧书签/深链自动升级到新入口。
 */
const routes: RouteRecordRaw[] = [
  {
    path: '/vangoagent',
    name: 'VangoAgent',
    meta: {
      icon: 'lucide:bot',
      order: 8,
      title: 'VangoAgent',
    },
    children: [
      {
        path: 'yanchang',
        name: 'VangoAgentYanchang',
        redirect: '/agent/yanchang',
        meta: {
          icon: 'lucide:route',
          openInNewWindow: true,
          title: '延长物流 | 现场助手',
        },
      },
      {
        path: 'biao',
        name: 'VangoAgentBiao',
        redirect: '/agent/biao',
        meta: {
          icon: 'lucide:file-search',
          openInNewWindow: true,
          title: '凡果智标 | 标讯快手',
        },
      },
      {
        path: 'jianyan',
        name: 'VangoAgentJianyan',
        redirect: '/agent/jianyan',
        meta: {
          icon: 'lucide:microscope',
          openInNewWindow: true,
          title: '佰美基因 | 智慧检验',
        },
      },
      {
        path: 'baixingle',
        name: 'VangoAgentBaixingle',
        redirect: '/agent/baixingle',
        meta: {
          icon: 'lucide:cross',
          openInNewWindow: true,
          title: '百姓乐 | 智慧经营',
        },
      },
      {
        path: 'crm',
        name: 'VangoAgentCrm',
        redirect: '/agent/crm',
        meta: {
          icon: 'lucide:funnel',
          openInNewWindow: true,
          title: '客户营销 | 增长助手',
        },
      },
      {
        path: 'erp',
        name: 'VangoAgentErp',
        redirect: '/agent/erp',
        meta: {
          icon: 'lucide:warehouse',
          openInNewWindow: true,
          title: '企业资源计划 | 资源助手',
        },
      },
      {
        path: 'mall',
        name: 'VangoAgentMall',
        redirect: '/agent/mall',
        meta: {
          icon: 'lucide:shopping-bag',
          openInNewWindow: true,
          title: '电商运营 | 运营助手',
        },
      },
    ],
  },
];

export default routes;
