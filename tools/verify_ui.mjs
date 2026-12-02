/** 页面健康断言：每页一行，输出 canvas 数 / console 错误 / 关键文本。 */
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const puppeteer = require(path.join(root, "collector/node_modules/puppeteer-core"));
const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";

const DEFAULT_PAGES = ["/", "/dashboard", "/archive", "/capabilities", "/market", "/settings"];
const base = process.argv[2] || "http://127.0.0.1:8765";
const pages = process.argv.slice(3).length ? process.argv.slice(3) : DEFAULT_PAGES;

const browser = await puppeteer.launch({
  executablePath: EDGE,
  headless: "new",
  args: ["--no-sandbox", "--lang=zh-CN"],
});

let failed = 0;
for (const pagePath of pages) {
  const page = await browser.newPage();
  await page.setViewport({ width: 1440, height: 900 });
  const errors = [];
  page.on("console", (m) => m.type() === "error" && errors.push(m.text().slice(0, 120)));
  page.on("pageerror", (e) => errors.push(String(e).slice(0, 120)));
  try {
    const url = base.replace(/\/$/, "") + pagePath;
    await page.goto(url, { waitUntil: "networkidle0", timeout: 30000 });
    await new Promise((r) => setTimeout(r, 1200));
    const stat = await page.evaluate(() => ({
      canvas: document.querySelectorAll("canvas").length,
      text: document.body.innerText.replace(/\s+/g, " ").slice(0, 120),
      broken: /没能读到数据|出错了|接口没回数据/.test(document.body.innerText),
    }));
    const ok = !stat.broken && errors.length === 0;
    if (!ok) failed += 1;
    console.log(`${ok ? "OK  " : "FAIL"} ${pagePath} canvas=${stat.canvas} errors=${errors.length} ${ok ? "" : errors.join(" | ")} :: ${stat.text}`);
  } catch (e) {
    failed += 1;
    console.log(`FAIL ${pagePath} 打开失败：${String(e).slice(0, 120)}`);
  } finally {
    await page.close();
  }
}
await browser.close();
process.exit(failed ? 1 : 0);
