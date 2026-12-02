// 智联招聘：直接抓 SSR 页面，不需要浏览器，也不需要登录。
// 页面里带 window.__INITIAL_STATE__（含 positionList、hasMore），纯 HTTP 即可。
const { parseSalary } = require("../lib/salary");

const UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";
const CITY_IDS = { 杭州: "653", 北京: "530", 上海: "538", 广州: "763", 深圳: "765", 成都: "801", 南京: "635", 武汉: "736" };

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function openSession() {
  return { ua: UA };
}

/** 从 HTML 里取出 __INITIAL_STATE__ 的 JSON（按大括号配对，避免正则截断）。 */
function extractState(html) {
  const marker = html.indexOf("__INITIAL_STATE__");
  if (marker < 0) return null;
  const start = html.indexOf("{", marker);
  if (start < 0) return null;
  let depth = 0;
  let inStr = false;
  let escaped = false;
  for (let i = start; i < html.length; i += 1) {
    const c = html[i];
    if (inStr) {
      if (escaped) escaped = false;
      else if (c === "\\") escaped = true;
      else if (c === '"') inStr = false;
      continue;
    }
    if (c === '"') inStr = true;
    else if (c === "{") depth += 1;
    else if (c === "}") {
      depth -= 1;
      if (depth === 0) {
        try {
          return JSON.parse(html.slice(start, i + 1));
        } catch (_) {
          return null;
        }
      }
    }
  }
  return null;
}

function listOf(value) {
  if (Array.isArray(value)) return value;
  if (value && typeof value === "object") return Object.values(value);
  return [];
}

function normalize(job, keyword) {
  const salaryText = job.salary60 || job.salaryReal || "";
  const sal = parseSalary(salaryText);
  const publish = String(job.publishTime || job.firstPublishTime || "");
  return {
    platform: "zhaopin",
    external_id: String(job.jobId || job.uuid || ""),
    title: job.name || job.jobName || "",
    company: job.companyName || "",
    city: job.workCity || job.cityDistrict || "",
    district: job.cityDistrict || "",
    salary_text: salaryText,
    salary_min: sal.min,
    salary_max: sal.max,
    salary_months: sal.months === 12 ? null : sal.months,
    experience: job.workingExp || "",
    degree: job.education || "",
    tags: [].concat(listOf(job.jobSkillTags), listOf(job.skillLabel), listOf(job.showSkillTags)).map((t) => (typeof t === "string" ? t : t && (t.name || t.labelName || ""))).filter(Boolean),
    industry: job.industryName || "",
    company_size: job.companySize || "",
    company_type: job.propertyName || "",
    url: job.positionURL || job.positionUrl || (job.jobId ? `https://www.zhaopin.com/jobdetail/${job.jobId}.htm` : ""),
    published_at: publish.slice(0, 10) || null,
    fetched_at: new Date().toISOString(),
    keyword,
    jd_text: job.jobDescription || job.jobSummary || null,
  };
}

async function collectKeyword(session, { keyword, city, cityCode, pages = 3, pageSize = 20, delayMs = 1200, log = () => {} }) {
  const cityId = CITY_IDS[city] || (/^\d+$/.test(String(cityCode)) && String(cityCode).length === 3 ? cityCode : "");
  if (!cityId) throw new Error(`智联没有城市 ${city} 的编号，请用 --city-code 指定（3 位，如杭州 653）`);
  const items = new Map();
  let total = null;
  let used = 0;
  for (let p = 1; p <= pages; p += 1) {
    const url = `https://sou.zhaopin.com/?jl=${cityId}&kw=${encodeURIComponent(keyword)}&p=${p}`;
    if (p === 1) log(`  ${url}`);
    const res = await fetch(url, {
      headers: { "User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9", Accept: "text/html,application/xhtml+xml" },
    });
    if (!res.ok) throw new Error(`智联返回 HTTP ${res.status}`);
    const state = extractState(await res.text());
    if (!state) throw new Error("智联页面结构变了：没找到 __INITIAL_STATE__");
    const list = state.positionList || [];
    for (const job of list) {
      const row = normalize(job, keyword);
      if (row.external_id && row.title) items.set(row.external_id, row);
    }
    used += 1;
    log(`  第 ${p} 页：${list.length} 条，累计 ${items.size}`);
    if (list.length === 0) break;
    await sleep(delayMs);
  }
  return { total, pages: used, items: Array.from(items.values()) };
}

module.exports = { openSession, collectKeyword, CITY_IDS };
