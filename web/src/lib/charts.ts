import type {
  AiScore,
  CapabilitiesPayload,
  Capability,
  GrowthPayload,
  MarketPayload,
  SalaryBand,
  SalaryPoint,
} from "@/lib/api";

/** 市场门槛换算成 0–100：模型给 0–5 刻度，旧快照可能是 0–100。 */
export function demandPercent(value: number | null | undefined) {
  if (value == null) return 0;
  return Math.round(value > 5 ? value : (value / 5) * 100);
}

/** 我的水平 − 市场门槛，单位是百分点（正=超出，负=不足）。 */
export function gapPercent(score: AiScore) {
  return Math.round(((score.my_score ?? 0) / 5) * 100) - demandPercent(score.market_demand);
}

/** 市场门槛统一到 0–5 刻度：模型给 0–5，旧快照可能是 0–100。 */
export function demandLevel(value: number | null | undefined) {
  if (value == null) return 0;
  return value > 5 ? value / 20 : value;
}

/** 分析师模式：模型给出的「我的水平 vs 市场门槛」，两条都换成 0–100 才可比。 */
export function aiScoreOption(scores: AiScore[]) {
  const names = scores.map((s) => s.name);
  const mine = scores.map((s) => Math.round(((s.my_score ?? 0) / 5) * 100));
  const demand = scores.map((s) => demandPercent(s.market_demand));
  return {
    grid: { left: 8, right: 16, top: 30, bottom: 4, containLabel: true },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params: { name: string; seriesName: string; value: number }[]) =>
        `<b>${params[0]?.name ?? ""}</b><br/>` +
        params.map((p) => `${p.seriesName}：${p.value}%`).join("<br/>"),
    },
    legend: { top: 0, left: 0, itemWidth: 10, itemHeight: 10, textStyle: AXIS_LABEL },
    xAxis: {
      type: "value",
      max: 100,
      axisLabel: { ...AXIS_LABEL, formatter: "{value}%" },
      splitLine: SPLIT_LINE,
    },
    yAxis: {
      type: "category",
      data: names,
      inverse: true,
      axisTick: { show: false },
      axisLine: AXIS_LINE,
      axisLabel: { fontSize: 12, color: "hsl(var(--foreground))" },
    },
    series: [
      {
        name: "我的水平",
        type: "bar",
        barMaxWidth: 12,
        barGap: "30%",
        data: mine,
        itemStyle: { color: "#4f46e5", borderRadius: [0, 3, 3, 0] },
        label: { show: true, position: "right", fontSize: 11, color: "hsl(var(--foreground))", formatter: "{c}%" },
      },
      {
        name: "市场门槛",
        type: "bar",
        barMaxWidth: 12,
        data: demand,
        itemStyle: { color: "rgba(139,92,246,.38)", borderRadius: [0, 3, 3, 0] },
        label: { show: true, position: "right", fontSize: 11, color: "hsl(var(--muted-foreground))", formatter: "{c}%" },
      },
    ],
  };
}

/** 分析师模式：把「我的水平 − 市场要求」画成差值条，一眼看出补哪块最划算。 */
export function aiGapOption(scores: AiScore[]) {
  const rows = scores
    .map((s) => ({ name: s.name, gap: gapPercent(s) }))
    .sort((a, b) => a.gap - b.gap);
  const span = Math.max(20, ...rows.map((r) => Math.abs(r.gap)));
  return {
    grid: { left: 8, right: 24, top: 8, bottom: 4, containLabel: true },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      formatter: (params: { name: string; value: number }[]) => {
        const value = params[0]?.value ?? 0;
        const word = value < 0 ? "还差" : "超出";
        return `<b>${params[0]?.name ?? ""}</b><br/>${word} ${Math.abs(value)} 个百分点`;
      },
    },
    xAxis: {
      type: "value",
      min: -span,
      max: span,
      axisLabel: { ...AXIS_LABEL, formatter: "{value}" },
      splitLine: SPLIT_LINE,
      axisLine: { ...AXIS_LINE, show: false },
    },
    yAxis: {
      type: "category",
      data: rows.map((r) => r.name),
      inverse: true,
      axisTick: { show: false },
      axisLine: AXIS_LINE,
      axisLabel: { fontSize: 12, color: "hsl(var(--foreground))" },
    },
    series: [
      {
        type: "bar",
        barMaxWidth: 14,
        data: rows.map((r) => ({
          value: r.gap,
          itemStyle: {
            color: r.gap < 0 ? "#e11d48" : "#0d9488",
            borderRadius: r.gap < 0 ? [3, 0, 0, 3] : [0, 3, 3, 0],
          },
          label: {
            show: true,
            position: r.gap < 0 ? "left" : "right",
            fontSize: 11,
            color: "hsl(var(--foreground))",
            formatter: () => (r.gap > 0 ? `+${r.gap}` : `${r.gap}`),
          },
        })),
      },
    ],
  };
}

/**
 * 定位四象限：一张图回答「我在这张图上的位置」。
 * x = 市场门槛，y = 我的水平，对角线 y=x：线上=超出、线下=不足。
 * 点的颜色只表达一件事（不足/超出），大小表达差距绝对值。
 */
export function aiPositionOption(scores: AiScore[]) {
  const points = scores.map((s, index) => {
    const mine = s.my_score ?? 0;
    const demand = s.market_demand ?? 0;
    const demandVal = demandLevel(demand);
    const gap = mine - demandVal;
    return {
      name: s.name,
      value: [demandVal, mine, gap],
      symbolSize: 18 + Math.min(16, Math.abs(gap) * 6),
      itemStyle: {
        color: gap < 0 ? "hsl(var(--danger))" : "hsl(var(--success))",
        opacity: 0.92,
        borderColor: "hsl(var(--card))",
        borderWidth: 1.5,
      },
      // 名字放不下（会互相压住），点上只留序号，名字在图下方按序号排一条
      label: {
        show: true,
        position: "inside" as const,
        formatter: String(index + 1),
        fontSize: 10,
        fontWeight: "bold" as const,
        color: "#fff",
      },
    };
  });
  return {
    grid: { left: 46, right: 24, top: 20, bottom: 34 },
    tooltip: {
      trigger: "item" as const,
      formatter: (p: { name: string; value: number[] }) => {
        const [demand, mine, gap] = p.value;
        const word = gap < 0 ? `还差 ${Math.abs(Math.round(gap * 20))} 个百分点` : `超出 ${Math.round(gap * 20)} 个百分点`;
        return `<b>${p.name}</b><br/>我的水平：${mine.toFixed(1)} / 5<br/>市场门槛：${demand.toFixed(1)} / 5<br/>${word}`;
      },
    },
    xAxis: {
      type: "value",
      name: "市场门槛 →",
      nameLocation: "middle" as const,
      nameGap: 26,
      min: 0,
      max: 5,
      interval: 1,
      axisLabel: { ...AXIS_LABEL, formatter: "{value}" },
      splitLine: SPLIT_LINE,
      axisLine: AXIS_LINE,
    },
    yAxis: {
      type: "value",
      name: "我的水平 →",
      nameLocation: "middle" as const,
      nameGap: 34,
      min: 0,
      max: 5,
      interval: 1,
      axisLabel: { ...AXIS_LABEL, formatter: "{value}" },
      splitLine: SPLIT_LINE,
      axisLine: AXIS_LINE,
    },
    series: [
      {
        type: "line",
        data: [[0, 0], [5, 5]],
        showSymbol: false,
        silent: true,
        lineStyle: { color: "hsl(var(--muted-foreground))", type: "dashed" as const, width: 1 },
        markArea: {
          silent: true,
          itemStyle: { color: "rgba(225,29,72,.045)" },
          data: [[{ xAxis: 0, yAxis: 0 }, { xAxis: 5, yAxis: 5 }]],
        },
      },
      { type: "scatter", data: points, z: 3 },
    ],
  };
}

/** 成长轨迹：按月的新增证据（原文/推断）柱 + 能力覆盖累积线。 */
/** 近 12 周事项柱状图：最近 4 周用实色，前面用淡色，虚线是全程均值。 */
export function weekBarsOption(weeks: { label: string; count: number }[], current = 4) {
  const values = weeks.map((week) => week.count);
  const average = values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : 0;
  return {
    grid: { left: 8, right: 12, top: 30, bottom: 4, containLabel: true },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    xAxis: {
      type: "category",
      data: weeks.map((week) => week.label),
      axisTick: { show: false },
      axisLine: AXIS_LINE,
      axisLabel: { fontSize: 11, color: "hsl(var(--muted-foreground))", interval: 0 },
    },
    yAxis: {
      type: "value",
      name: "事项",
      nameTextStyle: AXIS_LABEL,
      axisLabel: AXIS_LABEL,
      splitLine: SPLIT_LINE,
    },
    series: [
      {
        name: "事项",
        type: "bar",
        barMaxWidth: 22,
        data: values.map((value, index) => ({
          value,
          itemStyle: {
            color: index >= values.length - current ? "#4f46e5" : "#c7d2fe",
            borderRadius: [3, 3, 0, 0],
          },
        })),
        markLine: {
          silent: true,
          symbol: "none",
          lineStyle: { type: "dashed", color: "rgba(128,128,128,.55)" },
          label: { formatter: `均值 ${Math.round(average)}`, fontSize: 11, color: "hsl(var(--muted-foreground))", position: "insideEndTop" },
          data: [{ yAxis: Math.round(average) }],
        },
      },
    ],
  };
}

export function growthOption(data: GrowthPayload) {
  const months = data.months;
  return {
    grid: { left: 8, right: 8, top: 34, bottom: 4, containLabel: true },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    legend: { top: 0, right: 0, itemWidth: 10, itemHeight: 10, textStyle: { fontSize: 12 } },
    xAxis: {
      type: "category",
      data: months.map((point) => point.label),
      axisTick: { show: false },
      axisLine: { lineStyle: { color: "rgba(128,128,128,.35)" } },
      axisLabel: { fontSize: 12, color: "hsl(var(--muted-foreground))" },
    },
    yAxis: [
      {
        type: "value",
        name: "新增证据",
        nameTextStyle: { fontSize: 11, color: "hsl(var(--muted-foreground))" },
        splitLine: { lineStyle: { color: "rgba(128,128,128,.15)" } },
        axisLabel: { fontSize: 12, color: "hsl(var(--muted-foreground))" },
      },
      {
        type: "value",
        name: "覆盖能力",
        max: 10,
        nameTextStyle: { fontSize: 11, color: "hsl(var(--muted-foreground))" },
        splitLine: { show: false },
        axisLabel: { fontSize: 12, color: "hsl(var(--muted-foreground))" },
      },
    ],
    series: [
      {
        name: "原文证据",
        type: "bar",
        stack: "evidence",
        data: months.map((point) => point.fact),
        barMaxWidth: 26,
        itemStyle: { color: "#4f46e5" },
      },
      {
        name: "推断证据",
        type: "bar",
        stack: "evidence",
        data: months.map((point) => point.inferred),
        barMaxWidth: 26,
        itemStyle: { color: "#a5b4fc", borderRadius: [4, 4, 0, 0] },
      },
      {
        name: "覆盖能力",
        type: "line",
        yAxisIndex: 1,
        data: data.coverage.map((point) => point.covered),
        smooth: true,
        symbolSize: 5,
        lineStyle: { color: "#0d9488", width: 2 },
        itemStyle: { color: "#0d9488" },
      },
    ],
  };
}

const AXIS_LABEL = { fontSize: 12, color: "hsl(var(--foreground))" };
const AXIS_LINE = { lineStyle: { color: "rgba(128,128,128,.3)" } };
const SPLIT_LINE = { lineStyle: { color: "rgba(128,128,128,.15)" } };

const money = (value: number) => `¥${Math.round(value).toLocaleString()}`;

/** 热力图单元格：深色格用白字、浅色格用深字，否则默认白字在浅格上几乎看不见。 */
const heatCells = (points: [number, number, number][]) => {
  const max = Math.max(1, ...points.map((point) => point[2]));
  return points.map((point) => ({
    value: point,
    label: { color: point[2] / max > 0.5 ? "#ffffff" : "#52525b" },
  }));
};

/**
 * 需求与供给并排：左边是高薪岗位要求占比（%），右边是我的证据条数（条）。
 * 两个轴单位不同，刻意不折算成同一个分数，只做逐行对照。
 */
export function capabilityGapOption(items: Capability[], demand: CapabilitiesPayload["demand"]) {
  const share = new Map(demand.items.map((item) => [item.name, item.share]));
  // 按「岗位提到的比例」排序，而不是按复合缺口分：后者会把证据≥20 的维度压到 0 分，
  // 于是「44% 岗位要求、但证据很多」排在「11% 要求」下面，读起来像没排序。
  const rows = [...items].sort(
    (a, b) => (share.get(b.name) ?? 0) - (share.get(a.name) ?? 0) || b.evidence_count - a.evidence_count,
  );
  const names = rows.map((item) => item.name);
  const shareMax = Math.max(10, ...items.map((item) => share.get(item.name) ?? 0));
  const shareAxisMax = Math.ceil(shareMax / 10) * 10;

  return {
    tooltip: {
      trigger: "item",
      formatter: (params: { dataIndex: number }) => {
        const row = rows[params.dataIndex];
        if (!row) return "";
        const hit = demand.items.find((item) => item.name === row.name);
        const count = hit ? Math.round((hit.share * demand.postings) / 100) : 0;
        return [
          `<b>${row.name}</b>`,
          `高薪岗位要求 ${hit?.share ?? 0}%（${count} / ${demand.postings} 条）`,
          `我的证据 ${row.evidence_count} 条（原文 ${row.fact_count ?? 0} · 补全 ${row.inferred_count ?? 0}）`,
        ].join("<br/>");
      },
    },
    grid: [
      { left: 78, right: "53%", top: 38, bottom: 8 },
      { left: "55%", right: 56, top: 38, bottom: 8 },
    ],
    xAxis: [
      {
        type: "value",
        gridIndex: 0,
        max: shareAxisMax,
        name: "岗位要求占比",
        nameLocation: "middle",
        nameGap: 22,
        nameTextStyle: { fontSize: 11, color: "hsl(var(--muted-foreground))" },
        axisLabel: { ...AXIS_LABEL, formatter: "{value}%" },
        splitLine: SPLIT_LINE,
        axisLine: AXIS_LINE,
        axisTick: { show: false },
      },
      {
        type: "value",
        gridIndex: 1,
        name: "我的证据（条）",
        nameLocation: "middle",
        nameGap: 22,
        nameTextStyle: { fontSize: 11, color: "hsl(var(--muted-foreground))" },
        axisLabel: AXIS_LABEL,
        splitLine: SPLIT_LINE,
        axisLine: AXIS_LINE,
        axisTick: { show: false },
      },
    ],
    yAxis: [
      {
        type: "category",
        gridIndex: 0,
        inverse: true,
        data: names,
        axisLabel: AXIS_LABEL,
        axisTick: { show: false },
        axisLine: AXIS_LINE,
      },
      {
        type: "category",
        gridIndex: 1,
        inverse: true,
        data: names,
        axisLabel: { show: false },
        axisTick: { show: false },
        axisLine: { show: false },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        type: "bar",
        xAxisIndex: 0,
        yAxisIndex: 0,
        barMaxWidth: 12,
        data: rows.map((item) => share.get(item.name) ?? 0),
        itemStyle: { color: "#d97706", borderRadius: [0, 3, 3, 0] },
        label: { show: true, position: "right", formatter: "{c}%", fontSize: 11, color: "hsl(var(--muted-foreground))" },
      },
      {
        type: "bar",
        xAxisIndex: 1,
        yAxisIndex: 1,
        barMaxWidth: 12,
        data: rows.map((item) => item.evidence_count),
        itemStyle: { color: "#4f46e5", borderRadius: [0, 3, 3, 0] },
        label: { show: true, position: "right", formatter: "{c}", fontSize: 11, color: "hsl(var(--muted-foreground))" },
      },
    ],
  };
}

const SPLIT_AREA = {
  show: true,
  areaStyle: { color: ["rgba(128,128,128,.02)", "rgba(128,128,128,.05)"] },
};

/** 能力 × 月份：每月新增证据条数。补零对齐，避免「有证据的月份」自己决定横轴。 */
export function capabilityMonthOption(items: Capability[], axis: string[]) {
  const rows = [...items].sort((a, b) => b.evidence_count - a.evidence_count);
  const names = rows.map((item) => item.name);
  const data: [number, number, number][] = [];
  rows.forEach((row, y) => {
    axis.forEach((month, x) => {
      const hit = row.months.find((point) => point.month === month);
      data.push([x, y, hit ? hit.count : 0]);
    });
  });
  const max = Math.max(1, ...data.map((point) => point[2]));
  return {
    tooltip: {
      position: "top",
      formatter: (params: { value: number[] }) =>
        `${names[params.value[1]]} · ${axis[params.value[0]]}：${params.value[2]} 条证据`,
    },
    grid: { left: 78, right: 18, top: 10, bottom: 60 },
    xAxis: {
      type: "category",
      data: axis.map((month) => month.slice(2)),
      splitArea: SPLIT_AREA,
      axisLabel: AXIS_LABEL,
      axisTick: { show: false },
      axisLine: { show: false },
    },
    yAxis: {
      type: "category",
      data: names,
      inverse: true,
      splitArea: SPLIT_AREA,
      axisLabel: AXIS_LABEL,
      axisTick: { show: false },
      axisLine: { show: false },
    },
    visualMap: {
      min: 0,
      max,
      calculable: true,
      orient: "horizontal",
      left: "center",
      bottom: 4,
      itemWidth: 12,
      itemHeight: 100,
      textStyle: { fontSize: 11, color: "hsl(var(--muted-foreground))" },
      inRange: { color: ["rgba(79,70,229,.06)", "#a5b4fc", "#4f46e5"] },
    },
    series: [
      {
        type: "heatmap",
        data: heatCells(data),
        label: {
          show: true,
          fontSize: 11,
          formatter: (params: { value: number[] }) => (params.value[2] ? String(params.value[2]) : ""),
        },
        itemStyle: { borderColor: "rgba(128,128,128,.18)", borderWidth: 1 },
      },
    ],
  };
}

/** 只画我自己的强度形状：轴是 1–5 分，不再和岗位要求占比共轴。 */
export function strengthRadarOption(items: Capability[]) {
  return {
    tooltip: {
      formatter: (params: { value: number[] }) =>
        `平均强度 ${(params.value[0] ?? 0).toFixed(1)} / 5<br/>1 参与 → 5 定义方向并被外部验证`,
    },
    radar: {
      radius: "64%",
      indicator: items.map((item) => ({ name: item.name, max: 5 })),
      axisName: { color: "hsl(var(--muted-foreground))", fontSize: 12 },
      splitLine: { lineStyle: { color: "rgba(128,128,128,.22)" } },
      splitArea: { areaStyle: { color: ["rgba(128,128,128,.03)", "rgba(128,128,128,.07)"] } },
      axisLine: { lineStyle: { color: "rgba(128,128,128,.25)" } },
    },
    series: [
      {
        type: "radar",
        symbolSize: 5,
        data: [
          {
            name: "平均强度",
            value: items.map((item) => item.avg_strength ?? 0),
            itemStyle: { color: "#4f46e5" },
            areaStyle: { color: "rgba(79,70,229,.16)" },
            lineStyle: { color: "#4f46e5", width: 2 },
          },
        ],
      },
    ],
  };
}

/** 薪资散点：一个岗位一个点，横向抖动避免重叠；分位线与「你」的位置直接画出来。 */
export function salaryPointOption(data: MarketPayload) {
  const points: SalaryPoint[] = data.salary_points ?? [];
  const colors: Record<string, string> = { low: "#a5b4fc", mid: "#4f46e5", high: "#0d9488" };
  const jitter = (index: number) => Math.sin(index * 2.399963) * 0.95;
  const values = points.map((point) => point.salary);
  const all = [
    ...values,
    ...(data.p25 ? [data.p25] : []),
    ...(data.p50 ? [data.p50] : []),
    ...(data.p75 ? [data.p75] : []),
    ...(data.current_salary ? [data.current_salary] : []),
  ];
  const lo = all.length ? Math.min(...all) : 0;
  const hi = all.length ? Math.max(...all) : 1;
  const pad = Math.max((hi - lo) * 0.06, 500);

  const marks: Record<string, unknown>[] = [];
  const quantile = (value: number | null, _label: string) => {
    if (!value) return;
    marks.push({
      xAxis: value,
      lineStyle: { color: "rgba(113,113,122,.55)", type: "dashed", width: 1 },
      label: { show: false },
    });
  };
  quantile(data.p25, "低位");
  quantile(data.p50, "中位");
  quantile(data.p75, "高位");
  if (data.current_salary) {
    marks.push({
      xAxis: data.current_salary,
      lineStyle: { color: "#f43f5e", width: 2 },
      label: { show: false },
    });
  }

  return {
    tooltip: {
      formatter: (params: { dataIndex: number }) => {
        const point = points[params.dataIndex];
        if (!point) return "";
        return `${point.title}<br/>${point.company || "—"} · ${point.city}<br/>薪资中位 ${money(point.salary)}`;
      },
    },
    grid: { left: 16, right: 24, top: 38, bottom: 30, containLabel: false },
    xAxis: {
      type: "value",
      min: lo - pad,
      max: hi + pad,
      axisLabel: { ...AXIS_LABEL, formatter: (value: number) => `${Math.round(value / 1000)}k` },
      splitLine: SPLIT_LINE,
      axisLine: AXIS_LINE,
      axisTick: { show: false },
    },
    yAxis: { type: "value", min: -1.15, max: 1.15, show: false },
    series: [
      {
        type: "scatter",
        symbolSize: 9,
        data: points.map((point, index) => ({
          value: [point.salary, jitter(index)],
          itemStyle: { color: colors[point.band] ?? "#4f46e5", opacity: 0.75 },
        })),
        markLine: { silent: true, symbol: "none", data: marks },
      },
    ],
  };
}

/** 需求 × 能力：横轴高薪岗位要求占比，纵轴我的能力值（1–5）；虚线是均值。 */
export function fitQuadrantOption(fit: MarketPayload["fit"], strengthOf: Record<string, number | null> = {}) {
  const points = (fit ?? []).filter((point) => strengthOf[point.code] != null);
  if (!points.length) return {};
  const maxShare = Math.max(1, ...points.map((point) => point.high_share));
  const meanShare = points.reduce((sum, point) => sum + point.high_share, 0) / points.length;
  const meanStrength = points.reduce((sum, point) => sum + (strengthOf[point.code] ?? 0), 0) / points.length;
  const xMax = Math.max(maxShare * 1.2, meanShare * 1.5, 10);
  const yMax = 5.2;

  const area = (x1: number, y1: number, x2: number, y2: number, color: string, text?: string, position?: string) => [
    {
      xAxis: x1,
      yAxis: y1,
      itemStyle: { color },
      label: text ? { show: true, formatter: text, position, color: "hsl(var(--muted-foreground))", fontSize: 11 } : { show: false },
    },
    { xAxis: x2, yAxis: y2 },
  ];

  return {
    tooltip: {
      formatter: (params: { name: string; data: { raw: number[] } }) => {
        const raw = params.data?.raw ?? params.data as unknown as number[];
        return `${params.name}<br/>高薪岗位要求 ${raw[0]}%<br/>我的能力值 ${Number(raw[1]).toFixed(1)} / 5`;
      },
    },
    grid: { left: 52, right: 20, top: 34, bottom: 44, containLabel: false },
    xAxis: {
      type: "value",
      min: 0,
      max: Math.round(xMax),
      name: "高薪岗位要求占比",
      nameLocation: "middle",
      nameGap: 26,
      nameTextStyle: { fontSize: 11, color: "hsl(var(--muted-foreground))" },
      axisLabel: { ...AXIS_LABEL, formatter: "{value}%" },
      splitLine: SPLIT_LINE,
      axisLine: AXIS_LINE,
    },
    yAxis: {
      type: "value",
      min: 0,
      max: yMax,
      name: "我的能力值",
      nameLocation: "end",
      nameGap: 14,
      nameTextStyle: { fontSize: 11, color: "hsl(var(--muted-foreground))", align: "left" },
      axisLabel: AXIS_LABEL,
      splitLine: SPLIT_LINE,
      axisLine: AXIS_LINE,
    },
    series: [
      {
        type: "scatter",
        symbolSize: 12,
        data: points.map((point, index) => ({
          name: point.name,
          raw: [point.high_share, strengthOf[point.code] ?? 0],
          // 同值点位加微小错位，避免完全重叠；提示框仍显示真实值。
          value: [
            point.high_share + Math.sin(index * 2.399963) * 0.9,
            (strengthOf[point.code] ?? 0) + Math.cos(index * 1.618034) * 0.07,
          ],
        })),
        itemStyle: { color: "#4f46e5", opacity: 0.85 },
        label: { show: true, formatter: "{b}", position: "right", fontSize: 11, color: "hsl(var(--muted-foreground))" },
        labelLayout: { hideOverlap: true },
        markLine: {
          silent: true,
          symbol: "none",
          lineStyle: { color: "rgba(113,113,122,.45)", type: "dashed" },
          label: { show: false },
          data: [{ xAxis: meanShare }, { yAxis: meanStrength }],
        },
        markArea: {
          silent: true,
          data: [
            area(meanShare, meanStrength, xMax, yMax, "rgba(13,148,136,.06)"),
            area(meanShare, 0, xMax, meanStrength, "rgba(217,119,6,.08)", "优先补", "insideBottomRight"),
            area(0, meanStrength, meanShare, yMax, "rgba(79,70,229,.04)"),
            area(0, 0, meanShare, meanStrength, "rgba(128,128,128,.05)"),
          ],
        },
      },
    ],
  };
}

/** 能力 × 薪资档：每档岗位里提到该项能力的比例，同一行从低到高抬升的才是真优势。 */
export function bandHeatOption(bands: SalaryBand[]) {
  const codes: { code: string; name: string }[] = [];
  for (const band of bands) {
    for (const item of band.requirements) {
      if (!codes.some((known) => known.code === item.code)) codes.push({ code: item.code, name: item.name });
    }
  }
  const high = bands.find((band) => band.key === "high");
  const shareOf = (code: string) => high?.requirements.find((item) => item.code === code)?.share ?? 0;
  codes.sort((a, b) => shareOf(b.code) - shareOf(a.code));

  const data: [number, number, number][] = [];
  codes.forEach((capability, y) => {
    bands.forEach((band, x) => {
      const hit = band.requirements.find((item) => item.code === capability.code);
      data.push([x, y, hit ? hit.share : 0]);
    });
  });
  const max = Math.max(1, ...data.map((point) => point[2]));

  return {
    tooltip: {
      position: "top",
      formatter: (params: { value: number[] }) => {
        const band = bands[params.value[0]];
        return `${codes[params.value[1]].name} · ${band.name}档（n=${band.postings}）：${params.value[2]}% 的岗位提到`;
      },
    },
    grid: { left: 78, right: 18, top: 10, bottom: 58 },
    xAxis: {
      type: "category",
      data: bands.map((band) => band.name),
      splitArea: SPLIT_AREA,
      axisLabel: AXIS_LABEL,
      axisTick: { show: false },
      axisLine: { show: false },
    },
    yAxis: {
      type: "category",
      data: codes.map((capability) => capability.name),
      inverse: true,
      splitArea: SPLIT_AREA,
      axisLabel: AXIS_LABEL,
      axisTick: { show: false },
      axisLine: { show: false },
    },
    visualMap: {
      min: 0,
      max,
      calculable: true,
      orient: "horizontal",
      left: "center",
      bottom: 4,
      itemWidth: 12,
      itemHeight: 100,
      textStyle: { fontSize: 11, color: "hsl(var(--muted-foreground))" },
      inRange: { color: ["rgba(13,148,136,.06)", "#5eead4", "#0d9488"] },
    },
    series: [
      {
        type: "heatmap",
        data: heatCells(data),
        label: {
          show: true,
          fontSize: 11,
          formatter: (params: { value: number[] }) => (params.value[2] ? `${params.value[2]}%` : ""),
        },
        itemStyle: { borderColor: "rgba(128,128,128,.18)", borderWidth: 1 },
      },
    ],
  };
}

/** 能力形状：模型给的我 vs 市场门槛，两条都画在同一张雷达上。 */
export function aiShapeOption(
  caps: { code: string; name: string; level: number; market_demand: number }[],
) {
  return {
    tooltip: { trigger: "item" },
    legend: {
      top: 0,
      right: 8,
      itemWidth: 10,
      itemHeight: 10,
      textStyle: { fontSize: 11, color: "hsl(var(--muted-foreground))" },
    },
    radar: {
      radius: "62%",
      center: ["50%", "56%"],
      indicator: caps.map((cap) => ({ name: cap.name, max: 5 })),
      axisName: { color: "hsl(var(--muted-foreground))", fontSize: 12 },
      splitLine: { lineStyle: { color: "rgba(128,128,128,.22)" } },
      splitArea: { areaStyle: { color: ["rgba(128,128,128,.03)", "rgba(128,128,128,.07)"] } },
      axisLine: { lineStyle: { color: "rgba(128,128,128,.25)" } },
    },
    series: [
      {
        type: "radar",
        symbolSize: 5,
        data: [
          {
            name: "我的水平",
            value: caps.map((cap) => cap.level),
            itemStyle: { color: "#4f46e5" },
            areaStyle: { color: "rgba(79,70,229,.16)" },
            lineStyle: { color: "#4f46e5", width: 2 },
          },
          {
            name: "市场门槛",
            value: caps.map((cap) => cap.market_demand),
            itemStyle: { color: "#d97706" },
            areaStyle: { color: "rgba(217,119,6,.10)" },
            lineStyle: { color: "#d97706", width: 1.5, type: "dashed" },
          },
        ],
      },
    ],
  };
}

/** 薪资阶梯：模型给的三档区间，条形从下限画到上限，我的薪资一条竖线。 */
export function aiLadderOption(
  ladder: { key: string; name: string; from: number; to: number; judgement: string }[],
  current?: number | null,
) {
  const colors: Record<string, string> = { low: "#a5b4fc", mid: "#4f46e5", high: "#0d9488" };
  const values = ladder.flatMap((item) => [item.from, item.to]);
  if (current) values.push(current);
  const lo = values.length ? Math.min(...values) : 0;
  const hi = values.length ? Math.max(...values) : 1;
  const pad = Math.max((hi - lo) * 0.08, 1000);
  const marks = current
    ? [{
        xAxis: current,
        lineStyle: { color: "#f43f5e", width: 2 },
        label: { show: false },
      }]
    : [];

  return {
    tooltip: {
      trigger: "item",
      formatter: (params: { dataIndex: number }) => {
        const row = ladder[params.dataIndex];
        if (!row) return "";
        return `<b>${row.name}</b><br/>${money(row.from)} – ${money(row.to)}<br/>${row.judgement}`;
      },
    },
    grid: { left: 62, right: 24, top: 16, bottom: 26, containLabel: false },
    xAxis: {
      type: "value",
      min: lo - pad,
      max: hi + pad,
      axisLabel: { ...AXIS_LABEL, formatter: (value: number) => `${Math.round(value / 1000)}k` },
      splitLine: SPLIT_LINE,
      axisLine: AXIS_LINE,
      axisTick: { show: false },
    },
    yAxis: {
      type: "category",
      data: ladder.map((item) => item.name),
      inverse: true,
      axisLabel: AXIS_LABEL,
      axisTick: { show: false },
      axisLine: { show: false },
    },
    series: [
      {
        type: "bar",
        stack: "band",
        silent: true,
        barWidth: 16,
        itemStyle: { color: "transparent" },
        data: ladder.map((item) => item.from),
      },
      {
        type: "bar",
        stack: "band",
        barWidth: 16,
        data: ladder.map((item) => ({
          value: item.to - item.from,
          itemStyle: { color: colors[item.key] ?? "#4f46e5", borderRadius: 3 },
        })),
        label: {
          show: true,
          position: "right",
          fontSize: 11,
          color: "hsl(var(--muted-foreground))",
          formatter: (params: { dataIndex: number }) => {
            const row = ladder[params.dataIndex];
            return row ? `${Math.round(row.from / 1000)}–${Math.round(row.to / 1000)}k` : "";
          },
        },
        markLine: { silent: true, symbol: "none", data: marks },
      },
    ],
  };
}

/** 方向格局：模型给的每个方向的薪资区间与匹配度。 */
export function aiDirectionOption(
  directions: { name: string; salary_from: number; salary_to: number; judgement: string }[],
) {
  const values = directions.flatMap((item) => [item.salary_from, item.salary_to]);
  const lo = values.length ? Math.min(...values) : 0;
  const hi = values.length ? Math.max(...values) : 1;
  const pad = Math.max((hi - lo) * 0.08, 1000);

  return {
    tooltip: {
      trigger: "item",
      formatter: (params: { dataIndex: number }) => {
        const row = directions[params.dataIndex];
        if (!row) return "";
        return `<b>${row.name}</b><br/>${money(row.salary_from)} – ${money(row.salary_to)}<br/>${row.judgement}`;
      },
    },
    grid: { left: 86, right: 24, top: 16, bottom: 26, containLabel: false },
    xAxis: {
      type: "value",
      min: lo - pad,
      max: hi + pad,
      axisLabel: { ...AXIS_LABEL, formatter: (value: number) => `${Math.round(value / 1000)}k` },
      splitLine: SPLIT_LINE,
      axisLine: AXIS_LINE,
      axisTick: { show: false },
    },
    yAxis: {
      type: "category",
      data: directions.map((item) => item.name),
      inverse: true,
      axisLabel: AXIS_LABEL,
      axisTick: { show: false },
      axisLine: { show: false },
    },
    series: [
      {
        type: "bar",
        stack: "dir",
        silent: true,
        barWidth: 12,
        itemStyle: { color: "transparent" },
        data: directions.map((item) => item.salary_from),
      },
      {
        type: "bar",
        stack: "dir",
        barWidth: 12,
        data: directions.map((item) => ({
          value: item.salary_to - item.salary_from,
          itemStyle: { color: "#4f46e5", borderRadius: 3 },
        })),
        label: {
          show: true,
          position: "right",
          fontSize: 11,
          color: "hsl(var(--muted-foreground))",
          formatter: (params: { dataIndex: number }) => {
            const row = directions[params.dataIndex];
            return row ? `${Math.round(row.salary_from / 1000)}–${Math.round(row.salary_to / 1000)}k` : "";
          },
        },
      },
    ],
  };
}

