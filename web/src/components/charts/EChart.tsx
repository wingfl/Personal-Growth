import { useEffect, useRef, useState } from "react";
import * as echarts from "echarts/core";
import type { EChartsOption } from "echarts";
import { BarChart, HeatmapChart, LineChart, RadarChart, ScatterChart } from "echarts/charts";
import {
  GridComponent,
  LegendComponent,
  MarkAreaComponent,
  MarkLineComponent,
  TooltipComponent,
  VisualMapComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { cn } from "@/lib/utils";

// 只注册用到的图表与组件：完整包 1.3MB，按需引入后约 400KB
// 漏注册的图表不会报错、只会静默不画：散点要 ScatterChart，markLine/markArea 也要单独注册。
echarts.use([
  LineChart,
  BarChart,
  HeatmapChart,
  RadarChart,
  ScatterChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  VisualMapComponent,
  MarkLineComponent,
  MarkAreaComponent,
  CanvasRenderer,
]);

type Props = {
  // 允许对象字面量直接传入：ECharts 的类型要求字面量 as const，实践中过于繁琐
  option: EChartsOption | Record<string, unknown>;
  height?: number;
  className?: string;
  empty?: React.ReactNode;
};

const TOKEN = /var\(--([\w-]+)\)/g;

/**
 * 图表 option 里可以写 `var(--foreground)` 或 `hsl(var(--muted-foreground))`，
 * 画之前按当前主题解析成真实颜色。Canvas 不认识 CSS 变量，主题切换后
 * 只有重新解析一遍，坐标轴与标签的字色才会跟着变。
 */
function resolveTokens<T>(value: T, lookup: (name: string) => string): T {
  if (typeof value === "string") {
    if (!value.includes("var(--")) return value;
    return value.replace(TOKEN, (_, name: string) => lookup(name)) as unknown as T;
  }
  if (Array.isArray(value)) {
    return value.map((item) => resolveTokens(item, lookup)) as unknown as T;
  }
  if (value && typeof value === "object" && Object.getPrototypeOf(value) === Object.prototype) {
    const out: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value)) out[key] = resolveTokens(item, lookup);
    return out as unknown as T;
  }
  return value;
}

function readVar(name: string): string {
  const raw = getComputedStyle(document.documentElement).getPropertyValue(`--${name}`).trim();
  // 设计 token 存的是 HSL 三段值（如 "240 8% 96%"），拼回合法颜色
  return /^\d/.test(raw) ? raw : "";
}

const isDark = () => document.documentElement.classList.contains("dark");

/** ECharts 的最小封装：跟随容器尺寸、跟随明暗主题、卸载时销毁。 */
export function EChart({ option, height = 280, className, empty }: Props) {
  const node = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const [themeTick, setThemeTick] = useState(0);

  // 主题是 documentElement 上的 class，监听它才能在最浅的地方换色
  useEffect(() => {
    const observer = new MutationObserver(() => setThemeTick((tick) => tick + 1));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const target = node.current;
    if (!target) return;
    const instance = echarts.init(target, isDark() ? "dark" : undefined, { renderer: "canvas" });
    chart.current = instance;
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(target);
    return () => {
      observer.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, [themeTick]);

  useEffect(() => {
    if (!chart.current) return;
    const lookup = (name: string) => readVar(name);
    const resolved = resolveTokens(option, lookup) as Record<string, unknown>;
    const tooltip = resolved.tooltip;
    // 暗色主题自带背景色，会和卡片底色分层；统一交给页面控制背景
    chart.current.setOption(
      {
        backgroundColor: "transparent",
        textStyle: {
          color: `hsl(${readVar("foreground")})`,
          fontFamily: "inherit",
        },
        ...resolved,
        // 图例与坐标轴没单独指定字色的地方，跟着卡片前景色走
        legend: {
          textStyle: { color: `hsl(${readVar("foreground")})` },
          ...((resolved.legend as Record<string, unknown>) ?? {}),
        },
        // 提示框是 ECharts 自己插进 DOM 的绝对定位层，不写死颜色就会跟着
        // 内置主题走：暗色下偏灰、亮色下偏白，读起来都一样费劲。
        ...(tooltip
          ? {
              tooltip: {
                backgroundColor: `hsl(${readVar("card")})`,
                borderColor: `hsl(${readVar("border")})`,
                borderWidth: 1,
                padding: [8, 10],
                textStyle: { color: `hsl(${readVar("foreground")})`, fontSize: 12 },
                ...(tooltip as Record<string, unknown>),
              },
            }
          : {}),
      } as EChartsOption,
      true,
    );
  }, [option, themeTick]);

  if (empty) return <>{empty}</>;

  return <div ref={node} className={cn("w-full", className)} style={{ height }} role="img" />;
}
