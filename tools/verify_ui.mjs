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

// 服务器部署带口令时，先登录一次拿到会话 Cookie，后面每页共用
const PASSWORD = process.env.GROWTH_PASSWORD || "";
const PASSWORD_PATH = process.env.GROWTH_LOGIN_PATH || "/login";

const browser = await puppeteer.launch({
  executablePath: EDGE,
  headless: "new",
  // 用 IP 访问时 Edge 会拦（ERR_BLOCKED_BY_CLIENT）；MAP 一个假域名到同一 IP 即可
  args: ["--no-sandbox", "--lang=zh-CN", "--host-resolver-rules=MAP growth.local 110.42.250.139"],
});

let failed = 0;
let cookieHeader = "";
if (PASSWORD) {
  // 用 Node 直接登录拿 Set-Cookie，避免在页面里跑 fetch 触发跳转
  const loginUrl = base.replace(/\/$/, "") + PASSWORD_PATH.replace(/login$/, "api/auth/login");
  const origin = new URL(base).origin;
  // Node 侧不认 Chrome 的 host-resolver-rules：把域名换成真实 IP 再登录
  const realHost = process.env.GROWTH_REAL_HOST || "110.42.250.139";
  const nodeLoginUrl = loginUrl.replace(/\/\/[^/:]+/, "//" + realHost);
  const nodeOrigin = origin.replace(/\/\/[^/:]+/, "//" + realHost);
  const reply = await fetch(nodeLoginUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json", Origin: nodeOrigin },
    body: JSON.stringify({ password: PASSWORD }),
  });
  const setCookie = reply.headers.getSetCookie?.() || [];
  cookieHeader = setCookie.map((one) => one.split(";")[0]).join("; ");
  console.log(`登录${reply.ok ? "成功" : "失败(" + reply.status + ")"}，Cookie ${cookieHeader ? "已获取" : "缺失"}`);
}

for (const pagePath of pages) {
  const page = await browser.newPage();
  if (cookieHeader) await page.setExtraHTTPHeaders({ Cookie: cookieHeader });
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
