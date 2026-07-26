import { describe, expect, it } from 'vitest';

import {
  parseEchartsOption,
  parseSegments,
  serializeTableCsv,
  serializeTableMarkdown,
  serializeTableTsv,
} from './chartSegments';

describe('chartSegments', () => {
  it('parses valid echarts JSON fences as chart segments', () => {
    const segments = parseSegments('before\n```echarts\n{"series":[]}\n```\nafter');

    expect(segments).toHaveLength(3);
    expect(segments[1]).toEqual({ option: { series: [] }, type: 'chart' });
  });

  it('ignores copied outer markdown fences around echarts blocks', () => {
    const segments = parseSegments(`结论

\`\`\`\`
\`\`\`echarts
{"title":{"text":"经营看板"},"series":[]}
\`\`\`
\`\`\`\`

后续说明`);

    expect(segments).toEqual([
      { content: '结论', type: 'text' },
      { option: { series: [], title: { text: '经营看板' } }, type: 'chart' },
      { content: '后续说明', type: 'text' },
    ]);
  });

  it('removes unsafe formatter functions before parsing model-generated options', () => {
    const option = parseEchartsOption(`{
      "title": { "text": "2026年6月各商品线配送率排行" },
      "tooltip": {
        "trigger": "item",
        "formatter": function(params) { return params.name + "<br/>计划: " + planData[params.name]; }
      },
      "xAxis": { "type": "value", "name": "配送率(%)", "max": 100 },
      "yAxis": { "type": "category", "data": ["院外", "DTP"] },
      "series": [{
        "name": "配送率",
        "type": "bar",
        "itemStyle": {
          "color": function(params) {
            var colors = ["#91cc75", "#5470c6"];
            return colors[params.dataIndex];
          },
          "borderRadius": [0, 4, 4, 0]
        },
        "data": [
          { "value": 0.00, "plan": 338, "done": 0 },
          { "value": 97.98, "plan": 44443, "done": 43545 }
        ]
      }]
    }`);

    expect(option?.tooltip).toEqual({ trigger: 'item' });
    expect(option?.series?.[0]?.data?.[1]).toEqual({
      done: 43_545,
      plan: 44_443,
      value: 97.98,
    });
    expect(option?.series?.[0]?.itemStyle).toEqual({
      borderRadius: [0, 4, 4, 0],
    });
  });

  it('falls back to text for unrecoverable echarts fences', () => {
    const segments = parseSegments('```echarts\n{bad json}\n```');

    expect(segments).toEqual([
      { content: '```echarts\n{bad json}\n```', type: 'text' },
    ]);
  });

  it('extracts markdown tables as first-class table segments', () => {
    const segments = parseSegments(`📊 取数口径

| 项目 | 数据月份 | 金额 | 完成率 |
| --- | :---: | ---: | ---: |
| 零售总额 | 2026年5月 | 1,234.50 | 98.5% |
| 近效期 | 2026-05 | -42 | 7% |

后续说明`);

    expect(segments).toHaveLength(2);
    expect(segments[0]?.type).toBe('table');
    expect(segments[0]?.table?.title).toBe('📊 取数口径');
    expect(segments[0]?.table?.columns).toEqual(['项目', '数据月份', '金额', '完成率']);
    expect(segments[0]?.table?.align).toEqual(['left', 'center', 'right', 'right']);
    expect(segments[0]?.table?.inferredColumnTypes).toEqual([
      'text',
      'date',
      'number',
      'percent',
    ]);
    expect(segments[1]).toEqual({ content: '后续说明', type: 'text' });
  });

  it('keeps an incomplete streaming table stable as a loading segment', () => {
    const segments = parseSegments(`数据获取情况

| 导出文件 | 行数 |
| --- | ---:
| 明细`, { streaming: true });

    expect(segments).toEqual([
      {
        id: expect.stringMatching(/^tl-/),
        title: '数据获取情况',
        type: 'table-loading',
      },
    ]);
  });

  it('serializes table segments for spreadsheet and markdown export', () => {
    const [segment] = parseSegments(`结果表

| 项目 | 说明 |
| --- | --- |
| A, B | 含"引号" |
| C | 多行
`);

    expect(segment).toBeDefined();
    if (!segment) {
      throw new Error('expected segment');
    }
    expect(segment.type).toBe('table');
    if (segment.type !== 'table' || !segment.table) {
      throw new Error('expected table segment');
    }
    expect(serializeTableCsv(segment.table)).toBe(
      '项目,说明\n"A, B","含""引号"""\nC,多行',
    );
    expect(serializeTableTsv(segment.table)).toBe('项目\t说明\nA, B\t含"引号"\nC\t多行');
    expect(serializeTableMarkdown(segment.table)).toContain('### 结果表');
  });

  it('renders consecutive bold blockquotes as insight grid segments', () => {
    const segments = parseSegments(`> **「一般」商品线配送率偏低**
> 请货 31,282 条，完成率低于平均。

> **DTP/院外 配送率为 0%**
> 需要确认是否未纳入统计口径。`);

    expect(segments).toHaveLength(1);
    expect(segments[0]?.type).toBe('insight-grid');
    expect(segments[0]?.insights?.map((item) => item.title)).toEqual([
      '「一般」商品线配送率偏低',
      'DTP/院外 配送率为 0%',
    ]);
  });
});
