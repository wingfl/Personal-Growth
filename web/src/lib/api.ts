import { useCallback, useEffect, useState } from "react";

/** 与 app/web.py 返回结构对应的最小类型集合（只声明页面用到的字段） */
export type CapabilityTag = { name: string; count: number; avg_strength: number | null };

export type ItemCard = {
  id: string;
  title: string;
  occurred_at: string | null;
  date_precision: string | null;
  item_type: string | null;
  is_routine: boolean;
  is_follow_up_needed: boolean;
  project_id: string | null;
  project_name: string | null;
  /** 这条事项被确认到的能力（最多 3 项），带平均强度 */
  capabilities?: CapabilityTag[];
};

export type ProjectCard = {
  intro?: string | null;
  id: string;
  name: string;
  status: string | null;
  project_type?: string | null;
  my_role: string | null;
  goal: string | null;
  start_date?: string | null;
  end_date?: string | null;
  /** 事项的最早/最晚日期推出来的跨度（project.end_date 大多为空） */
  span_start?: string | null;
  span_end?: string | null;
  item_count: number;
  /** 项目下的能力值（按证据条数取前三） */
  capabilities?: CapabilityTag[];
  last_activity?: string | null;
  /** 近 12 周每周事项数，用于项目卡上的迷你趋势 */
  spark?: number[];
  updated_at?: string | null;
};

export type GrowthMonth = { month: string; label: string; fact: number; inferred: number };
export type GrowthPayload = {
  generated_at: string;
  months: GrowthMonth[];
  coverage: { month: string; label: string; covered: number }[];
  totals: { evidence: number; fact: number; inferred: number; capabilities: number };
};

export type Summary = {
  generated_at: string;
  counts: {
    items: number;
    projects: number;
    active_projects: number;
    documents: number;
    fragments: number;
    proposals: number;
  };
  trend: {
    weeks: { week_start: string; label: string; count: number }[];
    current_4w: number;
    previous_4w: number;
    delta_pct: number | null;
  };
  recent_items: ItemCard[];
  active_projects: ProjectCard[];
  /** 证据强度 1–5 各档条数 */
  strength: number[];
  todos: {
    pending_proposals: number;
    items_missing_domain: number;
    projects_missing_goal: number;
  };
  stages: unknown[];
};

export type Suggestion = {
  id: string;
  kind: string;
  severity: "high" | "medium" | "low";
  title: string;
  rationale: string;
  action: string;
  count: number;
};

export type GoalCard = {
  id: string;
  name: string;
  goal_type: string;
  description: string | null;
  status: string;
  start_date: string;
  end_date: string | null;
  date_precision: string | null;
  progress_percent: number;
  success_criteria: string | null;
  measurement_note: string | null;
  progress_note: string | null;
  project_id: string | null;
  project_name: string | null;
  domain_id: string | null;
  days_left: number | null;
};

export type Profile = {
  exists: boolean;
  display_name: string | null;
  current_title: string | null;
  company: string | null;
  industry: string | null;
  work_start_date: string | null;
  target_position: string | null;
  city: string | null;
  summary: string | null;
  years_of_experience: number | null;
  current_salary: number | null;
  expected_salary: number | null;
};

export type TargetRole = {
  id: string;
  name: string | null;
  role_family: string | null;
  city: string | null;
  level: string | null;
  keywords: string[];
  is_primary: boolean;
  is_active: boolean;
  notes: string | null;
};

export type RoleFamily = { code: string; label: string };

export type WorkHistory = {
  id: string;
  company: string | null;
  title: string | null;
  department: string | null;
  employment_type: string;
  city: string | null;
  start_date: string | null;
  end_date: string | null;
  is_current: boolean;
  salary: number | null;
  salary_months: number;
  summary: string | null;
  achievements: string | null;
  sort_order: number;
  months: number | null;
};

export type CareerPayload = {
  total: number;
  items: WorkHistory[];
  current: WorkHistory | null;
};

export type TargetRolesPayload = {
  total: number;
  items: TargetRole[];
  role_families: RoleFamily[];
};

export type MixRow = { key: string; count: number };

declare global {
  interface Window {
    /** 外壳启动时把访问令牌注入首页；浏览器里直接开页面时为空 */
    __GROWTH_TOKEN__?: string;
  }
}

/** 部署在子路径时（vite base）所有接口都要带前缀 */
const BASE = import.meta.env.BASE_URL.replace(/\/$/, "");

/** 令牌由服务端注入到 index.html；没有就退回本地开发的老行为 */
function authHeaders(): Record<string, string> {
  const token = typeof window === "undefined" ? undefined : window.__GROWTH_TOKEN__;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(BASE + path, {
    signal,
    headers: { Accept: "application/json", ...authHeaders() },
  });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (body?.detail) detail = body.detail;
    } catch {
      /* 非 JSON 错误体，保留状态码 */
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export type AsyncState<T> = {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
};

export function useApi<T>(path: string): AsyncState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    get<T>(path, controller.signal)
      .then((payload) => setData(payload))
      .catch((exc: Error) => {
        if (exc.name !== "AbortError") setError(exc.message);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [path, tick]);

  const reload = useCallback(() => setTick((value) => value + 1), []);
  return { data, error, loading, reload };
}

async function send<T>(path: string, method: "POST" | "DELETE", body?: unknown): Promise<T> {
  const response = await fetch(BASE + path, {
    method,
    headers: { "Content-Type": "application/json", Accept: "application/json", ...authHeaders() },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const payload = await response.json();
      if (payload?.detail) detail = payload.detail;
    } catch {
      /* 非 JSON 错误体，保留状态码 */
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export const api = {
  get,
  post: <T>(path: string, body?: unknown) => send<T>(path, "POST", body),
  del: <T>(path: string) => send<T>(path, "DELETE"),
};

export type LlmPreset = { id: string; label: string; base_url: string; models: string[] };

export type LlmSettings = {
  path: string;
  provider: string;
  base_url: string;
  model: string;
  timeout: number;
  max_tokens: number;
  has_key: boolean;
  key: string;
  key_source: string | null;
  key_store: string;
  stored_key: boolean;
  saved: boolean;
  legacy_path: string;
  legacy_has_key: boolean;
};

export type LlmPayload = { llm: LlmSettings; presets: LlmPreset[] };

export type RoleTemplateSummary = {
  file: string;
  code: string;
  tag: string;
  version: string | null;
  draft: boolean;
  competencies: number;
  activities: number;
};

export type RoleTemplatesPayload = {
  total: number;
  items: RoleTemplateSummary[];
  dir: string;
};

export type RoleTemplateLevel = {
  level: number;
  anchor: string;
  counter_example: string;
};

export type RoleTemplateCompetency = {
  code: string;
  name: string;
  group?: string | null;
  definition?: string | null;
  levels: RoleTemplateLevel[];
  evidence_rule?: string | null;
};

export type RoleTemplate = {
  schema: number;
  code: string;
  tag: string;
  version: string;
  draft: boolean;
  generated_at?: string;
  identity: {
    responsible_for: string[];
    not_responsible_for: string[];
    seniority_hint?: string;
  };
  activities: {
    id: string;
    name: string;
    triggers?: string[];
    outputs: string[];
    counter_examples: string[];
  }[];
  competencies: RoleTemplateCompetency[];
  scoring: {
    aggregate: string;
    min_evidence: number;
    unknown_policy: string;
    weights: Record<string, number>;
    rule?: string;
  };
  sources?: Record<string, unknown>;
  analysis?: Record<string, unknown>;
};

export type RoleTemplateDetail = {
  template: RoleTemplate;
  schema: { ok: boolean; problems: string[] };
};

export type RoleTemplateCheck = {
  file: string;
  code: string;
  tag: string;
  version: string | null;
  draft: boolean;
  ok: boolean;
  schema: { ok: boolean; problems: string[] };
  jd: {
    total: number;
    requirements: number;
    skipped: boolean;
    per_code: Record<string, { postings: number; quotes: { word: string }[] }>;
    zero: string[];
    zero_required: string[];
    zero_declared: string[];
    unmapped: { text: string }[];
    unmapped_postings: { title?: string }[];
    unmapped_ratio: number;
  } | null;
  history: {
    per_code: Record<string, {
      fact: number;
      inferred: number;
      avg_strength: number | null;
      known: boolean;
    }>;
    uncalibrated: string[];
  } | null;
};

export type RoleTemplateGenerated = {
  code: string;
  path: string | null;
  drafted_by: string;
  draft: boolean;
  competencies: number;
  activities: number;
  problems: string[];
  template: RoleTemplate;
};

export type DiagnoseReport = {
  app: { version: string; python: string; platform: string };
  paths: Record<string, string>;
  config: LlmSettings & { schema: number; role_template: string | null };
  secrets: { backend: string; path: string | null; service: string | null; names: string[] };
  model: { path: string; version: string; entities: number; enums: number };
  database: { path: string; exists: boolean };
  migration: { needed: boolean; done: boolean };
  /** 访问控制（服务器部署时才有意义）：口令是否启用、有效 API 令牌数 */
  auth: { enabled: boolean; path: string; password_updated_at: string | null; token_count: number };
  mcp: {
    available: boolean;
    command: string;
    runtime: Record<string, unknown> | null;
    connected: boolean;
    backend: string | null;
  };
  presets: LlmPreset[];
};

export type AgentLinkAgent = {
  id: string;
  label: string;
  kind: string;
  path: string;
  exists: boolean;
  writable: boolean;
  linked: boolean;
};

export type AgentLinkStatus = {
  ok: boolean;
  error?: string;
  agents: AgentLinkAgent[];
  installed: string[];
  linked: string[];
  runtime: string;
  running: boolean;
  backend: string | null;
  command: string;
  primary: string;
  snippet: string;
  snippets: Record<string, string>;
  /** 服务跑在服务器上时为 true：连接 agent 得在本机操作，界面只给提示 */
  server_mode?: boolean;
};

export type AgentLinkResult = {
  agent: string;
  path: string;
  state: "added" | "updated" | "already" | "dry_run";
  backup: string;
  snippet: string;
  status?: AgentLinkStatus;
};

export type KnowledgeState = {
  path: string;
  exists: boolean;
  readable: boolean;
  total: number;
  reports: number;
  others: number;
  error: string;
  sample?: { title: string; doc_type: string | null; chars: number }[];
};

export type KnowledgePayload = {
  docs_dir: string;
  effective_dir: string;
  label: string;
  only_reports: boolean;
  from_env: boolean;
  state: KnowledgeState;
};

export type KnowledgeScanItem = {
  title: string;
  doc_type: string | null;
  chars: number;
  published: string;
};

export type KnowledgeScan = {
  total: number;
  only_reports: boolean;
  items: KnowledgeScanItem[];
};

export type KnowledgePull = {
  total: number;
  imported: number;
  duplicated: number;
  failed: number;
  items: {
    title: string;
    doc_type: string | null;
    period_start: string | null;
    period_end: string | null;
    status: string;
    error?: string;
  }[];
};

export type CollectorPlatform = {
  id: string;
  label: string;
  usable: boolean;
  needs_browser: boolean;
  note: string;
};

export type CollectorState = {
  ok: boolean;
  node: string;
  node_ok: boolean;
  node_version: string;
  collector_dir: string;
  entry: string;
  entry_exists: boolean;
  platforms: CollectorPlatform[];
};

export type CollectorJob = {
  id: string;
  status: "running" | "done" | "failed";
  platform: string;
  platform_label: string;
  city: string;
  roles: string[];
  pages: number;
  started_at: string;
  finished_at: string | null;
  lines: string[];
  result: {
    fetched: number;
    elapsed: number;
    file: string;
    ingest?: { created: number; updated: number; skipped: number };
  } | null;
  error: string;
};

export type CollectorSchedule = {
  enabled: boolean;
  weekday: number;
  hour: number;
  last_run: string;
  weekday_label: string;
};

export type CollectorPayload = {
  state: CollectorState;
  settings: { platform: string; city: string; roles: string; pages: number };
  job: CollectorJob | null;
  schedule: CollectorSchedule;
};

export type LlmTestResult = {
  ok: boolean;
  model: string;
  base_url: string;
  duration_ms: number;
  usage: Record<string, number>;
  reply: string;
};

export type CapabilityEvidence = {
  id: string;
  evidence_type: string;
  strength: number | null;
  statement: string;
  strength_basis: string | null;
  occurred_at: string;
  item_title: string | null;
  project_name: string | null;
  is_fact?: number;
  fact_basis?: string | null;
};

export type Capability = {
  id: string;
  code: string;
  name: string;
  definition: string;
  typical_behavior: string | null;
  category: string;
  evidence_count: number;
  fact_count: number;
  inferred_count: number;
  avg_strength: number | null;
  fact_avg_strength: number | null;
  last_evidence_at: string | null;
  /** 强度 1–5 各有多少条证据 */
  strength_hist: number[];
  months: { month: string; count: number; avg_strength: number | null }[];
  recent: CapabilityEvidence[];
};

export type CapabilitiesPayload = {
  generated_at: string;
  framework: string;
  level_scale: string;
  summary: {
    capability_count: number;
    covered: number;
    evidence_total: number;
    fact_total: number;
    inferred_total: number;
    avg_strength: number | null;
    fact_avg_strength: number | null;
  };
  demand: {
    postings: number;
    p75: number | null;
    items: { code: string; name: string; postings: number; share: number }[];
  };
  categories: { name: string; capabilities: Capability[] }[];
  items: Capability[];
  /** 近 8 个月（含无证据月份），形如 2026-04 */
  month_axis: string[];
  ai?: CapabilityInsight | null;
};

/** 能力画像：模型推理出的能力水平与市场门槛（0–5） */
export type CapabilityInsight = {
  status?: string;
  headline: string;
  portrait: string;
  capabilities: { code: string; name: string; level: number; market_demand: number; judgement: string }[];
  generated_at?: string;
  model?: string;
  prompt_version?: number;
};

export type MarketTag = { tag: string; count: number };

export type MarketGroup = {
  role_family: string;
  keyword: string;
  postings: number;
  salary_lo: number | null;
  salary_hi: number | null;
  salary_samples: number;
  salary_p25: number | null;
  salary_p50: number | null;
  salary_p75: number | null;
  top_tags: MarketTag[];
  companies: string[];
  vs_current_pct?: number | null;
};

export type SalaryBand = {
  key: "low" | "mid" | "high";
  name: string;
  postings: number;
  salary_from: number | null;
  salary_to: number | null;
  requirements: { code: string; name: string; count: number; share: number }[];
};

export type CapabilityGap = {
  code: string;
  name: string;
  high_count: number;
  high_share: number;
  evidence: number;
  examples: string[];
  score: number;
};

export type SalaryBenchmark = {
  role_name: string;
  city: string;
  level: string;
  p25: number | null;
  p50: number | null;
  p75: number | null;
  period: string;
  source: string;
  source_url: string;
  sample_size: number | null;
  as_of: string;
  note: string;
};

export type SalaryPool = {
  min: number | null;
  max: number | null;
  step: number | null;
  salary: number | null;
  samples: number;
  bins: { from: number; to: number; count: number; ratio: number }[];
};

export type SalaryPoint = {
  salary: number;
  band: "low" | "mid" | "high";
  title: string;
  company: string;
  city: string;
};

/** 能力的需求（高薪岗位占比）与供给（我的证据数） */
export type AbilityFit = {
  code: string;
  name: string;
  high_count: number;
  high_share: number;
  evidence: number;
};

export type MarketPayload = {
  generated_at: string;
  role: string;
  city: string;
  cities: string[];
  total_postings: number;
  excluded: number;
  current_salary: number | null;
  expected_salary: number | null;
  salary_samples: number;
  p25: number | null;
  p50: number | null;
  p75: number | null;
  percentile: number | null;
  band: "low" | "mid" | "high" | null;
  band_name: string | null;
  next_band_at: number | null;
  to_next_band: number | null;
  bands: SalaryBand[];
  pool: SalaryPool;
  salary_points: SalaryPoint[];
  fit: AbilityFit[];
  high_postings: number;
  gaps: CapabilityGap[];
  recommendations: CapabilityGap[];
  benchmarks: SalaryBenchmark[];
  groups: MarketGroup[];
  chain: string | null;
  caveat: string;
  ai?: MarketInsight | null;
};

/** 市场分析：模型推理出的岗位门槛、我的位置与差距建议 */
export type MarketInsight = {
  status?: string;
  headline: string;
  threshold: string;
  position: string;
  gaps: { code: string; name: string; priority: number; analysis: string; action: string }[];
  salary_judgement: string;
  /** 模型给的薪资三档：from/to 是月薪整数 */
  salary_ladder?: { key: "low" | "mid" | "high"; name: string; from: number; to: number; judgement: string }[];
  /** 模型看的方向格局：每个方向的月薪区间与匹配度 */
  directions?: { name: string; salary_from: number; salary_to: number; judgement: string }[];
  /** 我在样本里的位置，0–100 */
  position_percent?: number | null;
  generated_at?: string;
  model?: string;
  prompt_version?: number;
};

/** 分析师模式（定位 + 成长叙事）的可视化结构 */
export type AiScore = { code: string; name: string; my_score: number; market_demand: number };
export type AiGrowth = {
  name: string;
  from: string;
  to: string;
  turning_point: string;
  meaning: string;
};
export type AiDetail = {
  code: string;
  name: string;
  priority?: number;
  analysis: string;
  action?: string;
};
export type AiReportPayload = {
  mode: "ai";
  status?: "empty";
  generated_at?: string;
  snapshot_id?: string;
  run_id?: string;
  model?: string;
  prompt_version?: number;
  template_version?: number;
  template_source?: string;
  headline: string;
  positioning: { fit: string; risk: string };
  scores: AiScore[];
  growth: AiGrowth[];
  gaps: AiDetail[];
  strengths: AiDetail[];
  next_steps: { title: string; action: string; priority: number }[];
  insights: string;
  template?: {
    tag: string;
    dimensions: string[];
    weights: Record<string, number>;
    lens: string;
    source: string;
  };
};

/** 管理页（/admin）聚合结构 */
export type AdminPayload = {
  prompt: {
    version: number;
    name: string;
    system_prompt: string;
    user_prompt_template: string;
    path: string;
  };
  templates: {
    total: number;
    items: { file: string; code: string; tag: string; version: number; draft?: boolean }[];
  };
  history: {
    total: number;
    items: {
      run_id: string;
      created_at: string;
      target_tag: string;
      headline: string;
      model: string;
      prompt_version: number;
      template_version: number;
      template_source: string;
    }[];
  };
  settings: {
    web: boolean;
    search_backend: string;
    fixed_codes: Record<string, unknown>[];
  };
  backends: { value: string; label: string }[];
  role_tags: string[];
  insights: {
    items: {
      kind: string;
      label: string;
      status: string;
      headline: string;
      prompt_version: number | null;
      model: string;
      generated_at: string | null;
    }[];
  };
};
