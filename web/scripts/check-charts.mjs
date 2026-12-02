// 图表冒烟检查：把真实 API payload 喂给每个 option 工厂，确认不抛错、条数与数据一致。
// 用法：先 `python -m app.web --port 8791`，再 `npm run check:charts -- http://127.0.0.1:8791`
import { build } from "esbuild";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const base = process.argv[2] ?? "http://127.0.0.1:8765";
const root = path.resolve(import.meta.dirname, "..");

const out = await build({
  entryPoints: [path.join(root, "src/lib/charts.ts")],
  bundle: true,
  format: "esm",
  write: false,
  platform: "node",
  logLevel: "silent",
});
const tmp = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "charts-")), "charts.mjs");
fs.writeFileSync(tmp, out.outputFiles[0].text);
const charts = await import(pathToFileURL(tmp).href);

const get = async (pathname) => {
  const response = await fetch(base + pathname);
  if (!response.ok) throw new Error(`${pathname} -> ${response.status}`);
  return response.json();
};

const cap = await get("/api/capabilities");
const mkt = await get("/api/market");
const items = cap.categories.flatMap((group) => group.capabilities);

let failed = 0;
function check(name, fn, verify) {
  try {
    const option = fn();
    const series = option.series ?? [];
    const detail = verify ? verify(option) : "";
    console.log(`OK   ${name}${detail ? "  " + detail : ""}  series=${series.length}`);
  } catch (error) {
    failed += 1;
    console.log(`FAIL ${name}  ${String(error && error.message ? error.message : error)}`);
  }
}

const expect = (actual, expected, label) => {
  if (actual !== expected) throw new Error(`${label}: ${actual} != ${expected}`);
  return `${label}=${actual}`;
};

check(
  "capabilityGapOption",
  () => charts.capabilityGapOption(items, cap.demand),
  (option) => expect(option.series[0].data.length, items.length, "rows"),
);
check(
  "capabilityMonthOption",
  () => charts.capabilityMonthOption(items, cap.month_axis),
  (option) => expect(option.series[0].data.length, items.length * cap.month_axis.length, "cells"),
);
check(
  "strengthRadarOption",
  () => charts.strengthRadarOption(items),
  (option) => expect(option.series[0].data[0].value.length, items.length, "axes"),
);
check(
  "salaryPointOption",
  () => charts.salaryPointOption(mkt),
  (option) => expect(option.series[0].data.length, mkt.salary_points.length, "points"),
);
check(
  "fitQuadrantOption",
  () => charts.fitQuadrantOption(mkt.fit),
  (option) => expect(option.series[0].data.length, mkt.fit.length, "points"),
);
check("bandHeatOption", () => charts.bandHeatOption(mkt.bands));

console.log("---");
console.log(
  `能力 ${items.length} 项 · 月份 ${cap.month_axis.length} 个 · 薪资点 ${mkt.salary_points.length} 个 · 高薪样本 ${mkt.high_postings} 条`,
);
process.exit(failed ? 1 : 0);
