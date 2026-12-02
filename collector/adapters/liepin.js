// 猎聘官方 MCP 采集：https://open-agent.liepin.com/mcp/user，x-user-token 鉴权。
// token 放 data/liepin-token.txt（已在 .gitignore），或用环境变量 LIEPIN_TOKEN。
// 协议：JSON-RPC over HTTP，streamable-http；一次 initialize 之后即可 tools/call。
const fs = require("fs");
const path = require("path");

const ENDPOINT = "https://open-agent.liepin.com/mcp/user";
const TOKEN_FILE = path.join(__dirname, "..", "..", "data", "liepin-token.txt");

function readToken() {
  if (process.env.LIEPIN_TOKEN) return process.env.LIEPIN_TOKEN.trim();
  try {
    return fs.readFileSync(TOKEN_FILE, "utf8").trim();
  } catch (_) {
    return "";
  }
}

async function rpc(token, body) {
  const res = await fetch(ENDPOINT, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      "x-user-token": token,
    },
    body: JSON.stringify(body),
  });
  const text = await res.text();
  if (!text.trim()) return {};
  try {
    return JSON.parse(text);
  } catch (_) {
    // 兜底：可能返回 SSE
    const line = text.split("\n").find((x) => x.startsWith("data:"));
    return line ? JSON.parse(line.slice(5).trim()) : {};
  }
}

async function openSession() {
  const token = readToken();
  if (!token) throw new Error(`缺少猎聘授权 Key：把 Key 写入 ${TOKEN_FILE} 后重试`);
  await rpc(token, {
    jsonrpc: "2.0", id: 1, method: "initialize",
    params: { protocolVersion: "2025-03-26", capabilities: {}, clientInfo: { name: "growth-collector", version: "0.1" } },
  });
  return token;
}

/** 调一个 MCP 工具，返回解析后的文本（多数工具返回 JSON 字符串）。 */
async function callTool(token, name, args) {
  const reply = await rpc(token, { jsonrpc: "2.0", id: Date.now(), method: "tools/call", params: { name, arguments: args } });
  const content = (reply.result && reply.result.content) || [];
  const text = content.map((c) => c.text || "").join("\n").trim();
  if (reply.result && reply.result.isError) throw new Error(`猎聘工具 ${name} 失败：${text.slice(0, 200)}`);
  try {
    return JSON.parse(text);
  } catch (_) {
    return text;
  }
}

const num = (v) => {
  const n = Number(String(v == null ? "" : v).replace(/[^\d.]/g, ""));
  return Number.isFinite(n) && n > 0 ? n : null;
};

/** 从任意层级的响应里找出职位数组（猎聘不同接口包装不同）。 */
function pickJobs(payload) {
  const seen = new Set();
  const out = [];
  const walk = (node) => {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) {
      node.forEach(walk);
      return;
    }
    const id = node.jobId || node.job_id || node.jobUnionId || node.id;
    const title = node.jobTitle || node.jobName || node.titleName || node.title;
    if (id && title) {
      const key = String(id);
      if (!seen.has(key)) {
        seen.add(key);
        out.push(node);
      }
      return;
    }
    Object.values(node).forEach(walk);
  };
  walk(payload);
  return out;
}

function normalize(job, keyword) {
  const id = String(job.jobId || job.job_id || job.jobUnionId || job.id);
  const title = job.jobTitle || job.jobName || job.titleName || job.title || "";
  const company = job.compName || job.companyName || (job.company && job.company.compName) || "";
  const salary = job.salary || job.salaryText || job.compSalary || "";
  const city = job.dq || job.city || job.address || "";
  return {
    platform: "liepin",
    external_id: id,
    title,
    company,
    city: String(city).split(/[·-]/)[0] || "",
    district: "",
    salary_text: typeof salary === "string" ? salary : "",
    salary_min: num(job.salaryMin || job.salaryFloor),
    salary_max: num(job.salaryCap),
    salary_months: null,
    experience: job.requireWorkYears || job.workYear || job.expReq || "",
    degree: job.requireEduLevel || job.eduLevel || job.degree || "",
    tags: Array.isArray(job.labels) ? job.labels : String(job.labels || "").split(",").filter(Boolean),
    industry: job.industry || job.compIndustry || "",
    company_size: job.compScale || job.companySize || "",
    company_type: job.compKind || job.companyType || "",
    url: job.jobUrl || (id ? `https://www.liepin.com/job/${id}.shtml` : ""),
    published_at: (job.refreshTime || job.updateTime || job.publishTime || "").slice(0, 10) || null,
    fetched_at: new Date().toISOString(),
    keyword,
    jd_text: job.jobDescribe || job.jobDescription || null,
  };
}

/** 按关键词逐页搜索；pageSize 上限以接口为准，拿不满就停。 */
async function collectKeyword(session, { keyword, city, pages = 3, pageSize = 50, log = () => {} }) {
  const items = new Map();
  let total = null;
  for (let page = 0; page < pages; page += 1) {
    const payload = await callTool(session, "search-jobs", {
      jobName: keyword,
      address: city,
      page,
      pageSize,
    });
    const jobs = pickJobs(payload);
    if (page === 0) total = jobs.length;
    for (const job of jobs) {
      const row = normalize(job, keyword);
      if (row.external_id && row.title) items.set(row.external_id, row);
    }
    log(`  第 ${page + 1} 页：${jobs.length} 条，累计 ${items.size}`);
    if (jobs.length < Math.min(pageSize, 20)) break;
  }
  return { total, pages, items: Array.from(items.values()) };
}

module.exports = { openSession, callTool, collectKeyword, TOKEN_FILE, pickJobs, normalize };
