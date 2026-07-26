// Chat 项目（=租户/能力域）定义与欢迎/引导元数据：从 index.vue 抽出（P1 架构解耦）。
import type { ProjectMeta } from './types';

export const DEFAULT_PROJECT = 'yanchang';

export const PROJECTS = [
  { key: 'yanchang', label: '延长物流', sub: '现场助手' },
  { key: 'biao', label: '凡果智标', sub: '标讯快手' },
  { key: 'jianyan', label: '佰美基因', sub: '智慧检验' },
  { key: 'baixingle', label: '百姓乐', sub: '智慧经营' },
  { key: 'crm', label: '客户营销', sub: '增长助手' },
  { key: 'erp', label: '企业资源计划', sub: '资源助手' },
  { key: 'mall', label: '电商运营', sub: '运营助手' },
] as const;

export const PROJECT_META: Record<string, ProjectMeta> = {
  biao: {
    headline: '凡果智标',
    logo: '/static/imgs/projects/biao-logo.webp',
    sub: '标讯快手',
    summary: '聚合招投标公告、预算与中标数据，辅助商机检索、统计分析和简报生成。',
    version: '1.01',
    welcome:
      '面向企业招投标团队的智能分析入口，支持项目检索、地区对比、预算口径归集和简报生成。',
    capabilities: [],
    guide: [
      {
        icon: 'lucide:search',
        prompt:
          '检索2026年6月陕西“大数据”相关招标公告，列出5个代表项目（项目名、采购人、预算/金额、发布日期、来源链接），并给出机会判断和数据口径。',
        title: '找项目机会',
      },
      {
        icon: 'lucide:bar-chart-3',
        prompt:
          '统计2026年6月中标公告：按地区输出TOP10，给出5月至6月趋势，并说明数据覆盖口径；适合的数据请配图表。',
        title: '做数据统计',
      },
      {
        icon: 'lucide:wallet-cards',
        prompt:
          '请按预算金额排序，统计2026年6月预算最高的招标项目TOP10，列出项目名、地区、采购人、预算金额和来源链接，并说明预算解析覆盖率。',
        title: '预算排行',
      },
      {
        icon: 'lucide:file-text',
        prompt:
          '生成一份2026年6月信息化/大数据方向标讯简报：覆盖招标与中标趋势、重点地区、预算特征、代表项目和3条商机建议。',
        title: '生成简报',
      },
    ],
  },
  yanchang: {
    headline: '延长物流',
    logo: '/static/imgs/projects/yanchang-logo.jpg',
    sub: '现场助手',
    summary: '面向物流现场的磅单识别、运输计划下达与出入库问数助手。',
    version: '1.01',
    welcome:
      '为延长石油物流现场设计，帮助识别磅单、复核吨位、下达运输计划、智能问数（出入库和运输计划）。',
    capabilities: [],
    guide: [
      {
        icon: 'lucide:scale',
        prompt:
          '只查询磅单库，不查询运输计划：统计所有已入库过磅记录的总车次和总净重，并按月份、煤种、站点分别输出 Markdown 表格，说明磅单识别/复核口径；不要输出 echarts 图表。',
        title: '磅单实绩',
      },
      {
        icon: 'lucide:clipboard-list',
        prompt:
          '只查询运输计划库：统计当前全部最新有效运输计划的计划条数和总计划吨位，并按月份、煤种、目的地输出 Markdown 表格，说明最新版本口径；不要输出 echarts 图表。',
        title: '运输计划',
      },
      {
        icon: 'lucide:route',
        prompt:
          '对运输计划与磅单实绩做一次覆盖对账：分别统计运输计划库和磅单库按月份的计划吨位、实际净重，输出 Markdown 对比表，标出只有计划或只有磅单的月份，并说明后续补录建议；不要输出 echarts 图表。',
        title: '计划实绩对账',
      },
    ],
  },
  jianyan: {
    headline: '佰美基因',
    logo: '/static/imgs/projects/baimei-logo.png',
    sub: '智慧检验',
    summary: '面向医学检验经营场景，支持数据质量体检、经营看板和价格稽核。',
    version: '1.01',
    welcome:
      '为医学检验机构设计，支持数据质量体检、经营看板、毛利分级、价格折扣稽核和 HIS 对账。',
    capabilities: [],
    guide: [
      {
        icon: 'lucide:heart-pulse',
        prompt:
          '给检验明细做一次数据质量体检：输出健康分、主要问题、问题字段、影响范围和优先整改建议。',
        title: '数据质量体检',
      },
      {
        icon: 'lucide:bar-chart-3',
        prompt:
          '生成检验经营看板：月度收入和检测量趋势、客户贡献TOP10、项目排名、收入分类，并配套说明关键经营结论。',
        title: '经营看板',
      },
      {
        icon: 'lucide:layers-3',
        prompt:
          '做客户毛利与分级分析：输出客户分层、毛利率区间、重点客户清单和差异化经营建议。',
        title: '客户毛利分级',
      },
      {
        icon: 'lucide:percent',
        prompt:
          '按陕西省挂牌价做价格稽核：分析折扣率分布、价格倒挂、乱价和未入册项目，注意不要把正常B2B折扣说成少收。',
        title: '价格稽核',
      },
      {
        icon: 'lucide:git-compare-arrows',
        prompt:
          '做HIS收费明细与检验明细对账：汇总匹配情况、差异类型、重点异常项目和后续核查建议。',
        title: 'HIS对账',
      },
    ],
  },
  baixingle: {
    headline: '百姓乐',
    logo: '/static/imgs/projects/baixingle-logo.webp',
    sub: '智慧经营',
    summary: '面向连锁药房经营分析场景，承接 arkClaw/OpenClaw 迁移技能，支持近效期预警、医保政策、配送、平台报表、涨价和绩效分析。',
    version: '1.00',
    welcome:
      '为百姓乐大药房智慧经营项目设计，优先调用已迁移的 arkClaw/OpenClaw skills，围绕库存效期、医保政策、配送、平台经营、涨价和业绩绩效输出可验证分析。',
    capabilities: [],
    guide: [
      {
        icon: 'lucide:calendar-clock',
        prompt:
          '计算2026年6月预警政策，生成预警及近效期政策报表；请说明效期分档、建议价规则、风险等级和输出文件。',
        title: '预警政策',
      },
      {
        icon: 'lucide:truck',
        prompt:
          '计算2026年6月配送数据，生成配送部月度报表；请汇总年计划完成、请货计划完成、配送率及环比/同比，并返回生成文件。',
        title: '配送月报',
      },
      {
        icon: 'lucide:chart-no-axes-combined',
        prompt:
          '核算2026年6月第三方平台报表，覆盖美团、淘宝闪购、百姓乐/京东订单、销售额、佣金、毛利和异常变化，并返回生成文件。',
        title: '平台报表',
      },
    ],
  },
  crm: {
    headline: '客户营销',
    logo: '/static/imgs/projects/biao-logo.webp',
    sub: '增长助手',
    summary: '面向传统行业 CRM 场景，支持线索转化、客户分层、合同回款和销售跟进分析。',
    version: '1.00',
    welcome:
      '为客户营销团队设计，基于生产 CRM 演示数据做线索-客户-商机-合同-回款全链路分析，帮助识别增长机会、重点客户和跟进风险。',
    capabilities: [],
    guide: [
      {
        icon: 'lucide:funnel',
        prompt:
          '分析今年客户营销漏斗：从线索、转客户、客户、成交客户、商机、合同到回款，给出关键转化结论、Top客户和口径说明。',
        title: '营销漏斗',
      },
      {
        icon: 'lucide:users-round',
        prompt:
          '按客户等级、行业和来源看客户分布，并列出合同金额Top10客户，说明客户结构和重点维护建议。',
        title: '客户分层',
      },
      {
        icon: 'lucide:wallet',
        prompt:
          '分析今年每月回款趋势、回款总额、合同金额对比和贡献最大的客户，指出现金回收风险。',
        title: '合同回款',
      },
      {
        icon: 'lucide:calendar-check',
        prompt:
          '检查销售跟进活跃度：按月统计跟进记录，列出逾期或待跟进客户，并给出优先跟进建议。',
        title: '跟进风险',
      },
    ],
  },
  erp: {
    headline: '企业资源计划',
    logo: '/static/imgs/projects/biao-logo.webp',
    sub: '资源助手',
    summary: '面向传统行业 ERP 经营场景，支持销售出库、采购入库、库存价值和往来伙伴分析。',
    version: '1.00',
    welcome:
      '为企业资源计划场景设计，围绕销售、采购、库存和往来伙伴数据，辅助经营复盘、库存预警和资源配置决策。',
    capabilities: [],
    guide: [
      {
        icon: 'lucide:truck',
        prompt:
          '分析今年销售出库月度趋势，列出客户销售Top10，并给出销售履约和客户集中度判断。',
        title: '销售出库',
      },
      {
        icon: 'lucide:package-plus',
        prompt:
          '分析今年采购入库月度趋势、采购金额和供应商Top10，判断供应商集中度和采购节奏。',
        title: '采购入库',
      },
      {
        icon: 'lucide:warehouse',
        prompt:
          '分析当前库存价值、存货价值Top商品和低库存商品，给出补货与库存结构建议。',
        title: '库存价值',
      },
      {
        icon: 'lucide:handshake',
        prompt:
          '列出 ERP 供应商和客户主数据样本，检查联系人、手机号、税率、状态等字段完整性和管理建议。',
        title: '往来伙伴',
      },
    ],
  },
  mall: {
    headline: '电商运营',
    logo: '/static/imgs/projects/biao-logo.webp',
    sub: '运营助手',
    summary: '面向传统行业商城经营场景，支持 GMV、订单、商品库存、会员增长、售后退款和流量行为分析。',
    version: '1.00',
    welcome:
      '为电商运营团队设计，基于商城交易、商品、会员、售后和行为数据，输出可用于经营例会的运营诊断和动作建议。',
    capabilities: [],
    guide: [
      {
        icon: 'lucide:shopping-bag',
        prompt:
          '分析今年商城GMV、订单状态、退款金额和商品销售Top，给出交易经营结论和口径说明。',
        title: '交易GMV',
      },
      {
        icon: 'lucide:boxes',
        prompt:
          '分析商品SPU/SKU库存和动销情况，找出库存高但销量低、以及需要关注的商品。',
        title: '商品库存',
      },
      {
        icon: 'lucide:user-round-plus',
        prompt:
          '分析今年会员新增趋势和会员等级分布，给出会员增长与精细化运营建议。',
        title: '会员增长',
      },
      {
        icon: 'lucide:refresh-ccw',
        prompt:
          '分析售后退款状态和退款商品Top，判断退款风险集中在哪些商品或类别。',
        title: '售后退款',
      },
      {
        icon: 'lucide:mouse-pointer-click',
        prompt:
          '从浏览、收藏、加购数据看商品热度和转化潜力，列出最值得运营跟进的商品。',
        title: '流量转化',
      },
    ],
  },
};

// 定时任务模板（对标 ArkClaw 模板卡，但绑定行业工具链——这是差异化）：
// 点击预填创建表单；prompt 面向"无用户上下文的无头一轮"，自带完整口径说明。
export interface TaskTemplate {
  name: string;
  prompt: string;
  schedule: { kind: string; expr?: string; tz?: string };
  title: string;
}

export const TASK_TEMPLATES: Record<string, TaskTemplate[]> = {
  biao: [
    {
      title: '标讯日报',
      name: '标讯日报',
      prompt:
        '生成一份今天的标讯日报：1) 统计今日新增招标/中标公告数量与可解析预算总额；2) 列出预算 TOP10 项目（含地区、行业、采购人）；3) 给出 3 条值得关注的商机点评。用 Markdown 输出，趋势/分布数据主动配图表。',
      schedule: { kind: 'cron', expr: '0 9 * * *', tz: 'Asia/Shanghai' },
    },
    {
      title: '中标周报',
      name: '中标周报',
      prompt:
        '生成本周中标周报：本周中标公告总量与金额、中标单位 TOP10、按行业和地区的分布、与上周对比的变化点。用 Markdown 输出并配图表。',
      schedule: { kind: 'cron', expr: '0 9 * * 1', tz: 'Asia/Shanghai' },
    },
  ],
  yanchang: [
    {
      title: '磅单日结',
      name: '磅单日结',
      prompt:
        '统计今天的磅单出入库情况：总车次、总净重，按煤种与站点分组小计，与昨日对比增减；如有异常磅单（净重/时间异常）单独列出。用 Markdown 输出。',
      schedule: { kind: 'cron', expr: '0 18 * * *', tz: 'Asia/Shanghai' },
    },
  ],
  jianyan: [
    {
      title: '经营周报',
      name: '检验经营周报',
      prompt:
        '出一份本周检验经营周报：本周检验量与收入、月度趋势对比、客户贡献 TOP10、项目排名变化、需要关注的价格折扣异常。用 Markdown 输出并配图表。',
      schedule: { kind: 'cron', expr: '30 9 * * 1', tz: 'Asia/Shanghai' },
    },
  ],
  baixingle: [
    {
      title: '近效期预警周报',
      name: '百姓乐近效期预警周报',
      prompt:
        '生成百姓乐本周近效期与库存预警周报：按门店、品类、风险等级汇总，列出重点商品和建议处理动作。优先使用已迁移的 arkClaw/OpenClaw skill。',
      schedule: { kind: 'cron', expr: '30 9 * * 1', tz: 'Asia/Shanghai' },
    },
  ],
  crm: [
    {
      title: '客户增长周报',
      name: '客户营销增长周报',
      prompt:
        '生成客户营销增长周报：本周线索、客户、商机、合同、回款、重点客户、逾期待跟进客户和下周优先动作。用 Markdown 输出并配适合的图表。',
      schedule: { kind: 'cron', expr: '0 9 * * 1', tz: 'Asia/Shanghai' },
    },
  ],
  erp: [
    {
      title: 'ERP经营周报',
      name: '企业资源计划经营周报',
      prompt:
        '生成ERP经营周报：销售出库、采购入库、库存价值、低库存预警、客户/供应商集中度和资源配置建议。用 Markdown 输出并配适合的图表。',
      schedule: { kind: 'cron', expr: '15 9 * * 1', tz: 'Asia/Shanghai' },
    },
  ],
  mall: [
    {
      title: '电商运营日报',
      name: '电商运营日报',
      prompt:
        '生成电商运营日报：GMV、订单状态、退款、商品销售Top、会员新增、流量收藏加购和重点运营动作。用 Markdown 输出并配适合的图表。',
      schedule: { kind: 'cron', expr: '0 9 * * *', tz: 'Asia/Shanghai' },
    },
  ],
};
