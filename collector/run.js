// 招聘市场采集器入口：按目标方向 + 城市，每周拉一次岗位列表，落成 JSONL 供 app 侧 ingest。
// 用法：
//   node run.js --city 杭州 --roles "产品经理,AI产品经理,数据产品经理" --pages 1
//   node run.js --dry-run            # 只跑 1 页验证链路
const fs = require("fs");
const path = require("path");

// 适配器按需加载：服务器镜像里只有智联（纯 HTTP，不需要浏览器），
// 51job / BOSS / 猎聘 依赖 puppeteer-core 或浏览器，只有本机装得上。
const ADAPTERS = {
  zhaopin: () => require("./adapters/zhaopin"),
  "51job": () => require("./adapters/51job"),
  boss: () => require("./adapters/boss"),
  liepin: () => require("./adapters/liepin"),
};

function loadAdapter(platform) {
  const factory = ADAPTERS[platform];
  if (!factory) throw new Error(`不认识的平台：${platform}（可选：${Object.keys(ADAPTERS).join(" / ")}）`);
  try {
    return factory();
  } catch (err) {
    if (String(err).includes("Cannot find module")) {
      throw new Error(
        `平台 ${platform} 需要浏览器依赖，这个环境里没有装（服务器上只能用 zhaopin）`);
    }
    throw err;
  }
}

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (!a.startsWith("--")) continue;
    const key = a.slice(2);
    const next = argv[i + 1];
    if (next && !next.startsWith("--")) {
      out[key] = next;
      i += 1;
    } else {
      out[key] = true;
    }
  }
  return out;
}

function weekTag(d = new Date()) {
  const t = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()));
  const day = t.getUTCDay() || 7;
  t.setUTCDate(t.getUTCDate() + 4 - day);
  const yearStart = new Date(Date.UTC(t.getUTCFullYear(), 0, 1));
  const week = Math.ceil(((t - yearStart) / 86400000 + 1) / 7);
  return `${t.getUTCFullYear()}W${String(week).padStart(2, "0")}`;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const city = args.city || "杭州";
  const cityCode = args["city-code"] || "080200";
  const roles = (args.roles || "产品经理,AI产品经理,数据产品经理,B端产品经理,平台产品经理,系统产品经理,高级产品经理,SaaS产品经理,中台产品经理,ERP产品经理,游戏产品经理,工具产品经理").split(",").map((s) => s.trim()).filter(Boolean);
  const pages = Number(args.pages || 3);
  const pageSize = Number(args["page-size"] || 50);
  const delayMs = Number(args.delay || 2500);
  const dryRun = Boolean(args["dry-run"]);
  const sinceDays = Number(args["since-days"] || 0);
  const platform = String(args.platform || "51job");
  const profile = args.profile ? path.resolve(process.cwd(), args.profile) : path.join(__dirname, "..", "data", "browser-profile");
  const adapter = loadAdapter(platform);
  const headless = !args.show;
  const outDir = path.resolve(__dirname, "..", "data", "market", "raw", weekTag());
  fs.mkdirSync(outDir, { recursive: true });

  const log = (msg) => console.log(`[${new Date().toISOString().slice(11, 19)}] ${msg}`);
  log(`采集开始：${roles.join(" / ")} @ ${city}（${cityCode}），每方向 ${dryRun ? 1 : pages} 页`);

  const plainHttp = platform === "liepin" || platform === "zhaopin";
  const { launch } = plainHttp ? { launch: null } : require("./lib/browser");
  const browser = plainHttp ? null : await launch({ headless, profile: platform === "boss" ? profile : "" });
  const byId = new Map();
  const meta = { week: weekTag(), city, city_code: cityCode, platform, roles, pages: dryRun ? 1 : pages, started_at: new Date().toISOString(), sources: {} };

  let session = plainHttp
    ? await adapter.openSession()
    : await adapter.openSession(browser, { keyword: roles[0], cityCode, interactive: !headless, log });
  try {
    for (const role of roles) {
      log(`方向：${role}`);
      let res;
      try {
        res = await adapter.collectKeyword(session, { keyword: role, city, cityCode, pages: dryRun ? 1 : pages, pageSize, delayMs, log });
      } catch (err) {
        log(`  方向失败：${String(err).slice(0, 120)}`);
        meta.sources[role] = { total: null, pages: 0, fetched: 0, error: String(err).slice(0, 200) };
        continue;
      }
      if (res.total === 0) {
        // 偶尔会碰上会话失效：换一个新页面再试（旧页面不再复用）
        log("  该方向返回 0 条，重开会话后重试一次");
        const old = session;
        session = plainHttp
          ? session
          : await adapter.openSession(browser, { keyword: role, cityCode, interactive: !headless, log });
        if (old && old.close) await old.close().catch(() => {});
        res = await adapter.collectKeyword(session, { keyword: role, city, cityCode, pages: dryRun ? 1 : pages, pageSize, delayMs, log });
      }
      meta.sources[role] = { total: res.total, pages: res.pages, fetched: res.items.length };
      for (const item of res.items) {
        const key = `${item.platform}:${item.external_id}`;
        if (byId.has(key)) {
          byId.get(key).matched_keywords.push(role);
        } else {
          byId.set(key, { ...item, matched_keywords: [role] });
        }
      }
      await new Promise((r) => setTimeout(r, 2500));
    }
  } finally {
    if (session && session.close) await session.close().catch(() => {});
    if (browser) await browser.close();
  }

  let items = Array.from(byId.values());
  // 从最新发布开始用：先按发布日期倒序，必要时只保留最近 N 天
  items.sort((a, b) => String(b.published_at || "").localeCompare(String(a.published_at || "")));
  if (sinceDays > 0) {
    const floor = new Date(Date.now() - sinceDays * 86400000).toISOString().slice(0, 10);
    const before = items.length;
    items = items.filter((x) => !x.published_at || x.published_at >= floor);
    log(`按 ${sinceDays} 天过滤：${before} → ${items.length} 条`);
  }
  const stamp = new Date().toISOString().slice(0, 10);
  const outFile = path.join(outDir, `${platform}-${city}-${stamp}.jsonl`);
  // 同一天多次采集（不同关键词分批跑）要合并，不能覆盖：按 platform:external_id 去重后写回
  const merged = new Map();
  if (fs.existsSync(outFile)) {
    for (const line of fs.readFileSync(outFile, "utf8").split("\n")) {
      if (!line.trim()) continue;
      try {
        const old = JSON.parse(line);
        merged.set(`${old.platform}:${old.external_id}`, old);
      } catch (_) {}
    }
  }
  const before = merged.size;
  for (const item of items) {
    const key = `${item.platform}:${item.external_id}`;
    const prev = merged.get(key);
    if (prev) {
      const kw = new Set([].concat(prev.matched_keywords || [], item.matched_keywords || []));
      prev.matched_keywords = Array.from(kw);
      merged.set(key, { ...item, matched_keywords: prev.matched_keywords });
    } else {
      merged.set(key, item);
    }
  }
  const all = Array.from(merged.values()).sort((a, b) => String(b.published_at || "").localeCompare(String(a.published_at || "")));
  fs.writeFileSync(outFile, all.map((x) => JSON.stringify(x)).join("\n") + (all.length ? "\n" : ""), "utf8");
  if (before) log(`合并同日已有 ${before} 条 → ${all.length} 条`);
  meta.finished_at = new Date().toISOString();
  meta.total_unique = all.length;
  meta.newest_published_at = all[0] && all[0].published_at || null;
  fs.writeFileSync(path.join(outDir, "meta.json"), JSON.stringify(meta, null, 2), "utf8");
  log(`完成：${items.length} 条唯一岗位 → ${outFile}`);
  log(`覆盖：${meta.sources && Object.entries(meta.sources).map(([k, v]) => `${k} ${v.fetched}/${v.total ?? "?"}`).join("；")}`);
}

main().catch((err) => {
  console.error("采集失败：", err && err.stack ? err.stack : err);
  process.exit(1);
});
