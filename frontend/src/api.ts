export const protocols = {
  anthropic: 'Anthropic Messages（原生）',
  chat: 'OpenAI Chat Completions',
  responses: 'OpenAI Responses API',
}
export const authTypes = { bearer: 'ANTHROPIC_AUTH_TOKEN', 'x-api-key': 'ANTHROPIC_API_KEY' }
export type Config = {
  provider: string
  website: string
  base_url: string
  effort: string
  protocol: keyof typeof protocols
  auth: keyof typeof authTypes
}
export type Section = {
  name: string
  description: string
  checks: string[]
  applicable: number
  total: number
  default: boolean
}
export const channels = { 'aws-bedrock': 'Amazon Bedrock', 'claude-subscription': 'Claude 订阅号' }
export type ChannelId = keyof typeof channels
/** 可选渠道，models 为其中有同型号基线的模型。 */
export type Channel = { id: ChannelId; label: string; models: string[] }
export type RunOptions = {
  sections: string[]
  stream: boolean
  repeat: 1 | 10
  // 渠道没有默认值，开始测试前必须选择。
  channel?: ChannelId
}
export const PARAM_SECTION = '参数验证'
export const sectionName = (name: string) => (name === PARAM_SECTION ? '参数对齐测试' : name)
export type Task = {
  id: string
  // 旧任务没有运行选项，当时固定使用流式并运行全部项目。
  config: Config & { header_names: string[] } & Partial<RunOptions>
  models: string[]
  version: number
  created: number
  ended: number | null
  status: 'running' | 'completed' | 'failed' | 'interrupted' | 'cancelled'
  message: string
}
export type HistoryItem = Task & { total: number; done: number }
export type Row = {
  key: string
  seq: number
  model: number
  id: string
  title: string
  dimension: string
  param: string
  group: string
  severity: string
  applicable: boolean
  status: 'waiting' | 'running' | 'passed' | 'failed' | 'error' | 'skipped' | 'na' | 'interrupted'
  duration_ms?: number
  requests?: number
  note?: string
  expected?: string
  verdict?: string
  input_tokens?: number | null
  output_tokens?: number | null
  cache_read_input_tokens?: number | null
  cache_creation_input_tokens?: number | null
  latencies?: (number | null)[][]
}
export type Snapshot = Task & { cases: Row[] }
export type Attempt = {
  status: number | null
  label?: string
  round: number
  retry: number
  latency_ms: number
  ttfb_ms: number | null
  first_text_ms: number | null
  first_token_ms: number | null
  truncated?: boolean
  summary_only?: boolean
  raw_bytes?: number
  request?: { method: string; url: string; body: unknown; headers: Record<string, string> }
  body?: unknown
  headers?: Record<string, string>
  raw_text?: string
  stream_error?: string
  error?: string
}
export type Result = {
  truncated?: boolean
  attempts: Attempt[]
  metrics: Record<string, unknown>
  detail_rows: unknown[]
  issues: { level: string; message: string }[]
}
export type CheckState = 'pass' | 'partial' | 'fail' | 'na'
type Check = { name: string; note: string; state: CheckState; seq: number | null }
/** 测试汇总页的评分卡，由 backend/scorecard.py 生成。 */
export type Scorecard = {
  total: number | null
  complete: boolean
  counts: Record<'pass' | 'partial' | 'fail', number>
  conclusion: { label: string; tone: CheckState; text: string }
  response_model: string | null
  channel: string
  stream_latency_ms: number | null
  tokens_per_second: number | null
  sections: {
    name: string
    score: number
    full: number
    items: (Check & { description: string; score: number | null })[]
  }[]
  attribution: {
    title: string
    caption: string
    bars: { name: string; percent: number; claimed: boolean }[]
    state: CheckState
    note: string
    facts: [string, string][]
    seq: number | null
  } | null
  cache: { passed: number; assessed: number; items: Check[] } | null
  params: {
    passed: number
    assessed: number
    rate: string
    facts: { name: string; value: string; state: CheckState }[]
    unsupported: { title: string; seq: number }[]
  } | null
  rates: { scope: string; name: string; passed: number; assessed: number; rate: string }[]
  http: Partial<
    Record<'ok' | 'client_error' | 'limited' | 'server_error' | 'other' | 'incomplete', number>
  >
  concurrency: { stable: string; limited: string } | null
}
export type Baseline = {
  provider: ChannelId
  label: string
  model: string
  version: string
  tested_at: string
}
export type AlignTone = 'pass' | 'warn' | 'fail' | 'info' | 'skip'
export type AlignedRow = {
  role: 'base' | 'ref' | 'platform'
  provider: string
  seq: number
  title: string
  value: string
  kind: string
  http: number | null
  conclusion: string
  note: string
  tone: AlignTone
  raw: string
}
/** 参数对齐页的数据，由 backend/alignment 生成。 */
export type Aligned = {
  baseline: Baseline | null
  references: Baseline[]
  notices: string[]
  counts: { code: string; label: string; tone: AlignTone; description: string; count: number }[]
  groups: {
    seq: number
    id: string
    param: string
    top: string
    kind: string
    code: string
    status: Row['status']
    judgement: string
    rows: AlignedRow[]
  }[]
}
export async function api<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  let res: Response
  try {
    res = await fetch('/api/' + path, {
      signal,
      ...(body === undefined
        ? {}
        : {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
          }),
    })
  } catch {
    throw new Error('无法连接 Benchley 服务，请检查网络后重试')
  }
  if (!res.ok) {
    const data = await res.json().catch(() => ({}))
    throw new Error(typeof data.detail === 'string' ? data.detail : '请求失败，HTTP ' + res.status)
  }
  return res.json()
}
export const fmtDate = (t: number) =>
  new Date(t * 1000).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
export const ms = (v?: number | null) =>
  v == null ? '—' : v < 1000 ? v + ' ms' : (v / 1000).toFixed(2) + ' s'
export const num = (v?: number | null) => (v == null ? '—' : v.toLocaleString('zh-CN'))

export const apiFormats = {
  anthropic: 'Anthropic Messages',
  chat: 'Chat Completions',
  responses: 'Responses',
  gemini: 'Gemini generateContent',
}
export const reasoningLevels = ['low', 'medium', 'high', 'xhigh', 'max']
export type ModelSetting = {
  id: string
  context_window: number
  max_output_tokens: number
  reasoning_levels: string[]
}
export type ModelProvider = {
  id: number
  name: string
  format: keyof typeof apiFormats
  base_url: string
  auth: keyof typeof authTypes
  enabled: boolean
  header_names: string[]
  models: ModelSetting[]
}
export type ReaderChoice = { provider_id: number; model_id: string; reasoning: string | null }
export type ModelSettings = { providers: ModelProvider[]; reader: ReaderChoice | null }

export const verdicts = {
  replace: '可替代官方端点',
  conditional: '有条件替代',
  reject: '不建议替代',
  insufficient: '证据不足',
}
export type Point = { lead: string; detail: string; refs: string[] }
export type Interpretation = {
  verdict: keyof typeof verdicts
  summary: string
  replacement: Point[]
  risks: Point[]
  usable: Point[]
  advice: Point[]
  cases: Record<string, { model: number; seq: number; title: string }>
  partial: boolean
  /** 旧版本生成的解读没有复核记录。 */
  review?: {
    read: string[]
    unread: string[]
    retests: { ref: string; before: string; status: string; note: string | null }[]
  }
}
export type Analysis = {
  model: string
  updated: number | null
  /** 提交这份报告的会话，旧报告为空。 */
  chat: string
  result: Interpretation | null
}
export type ChatStatus = 'running' | 'waiting' | 'idle' | 'failed'
export type ChatSummary = {
  id: string
  title: string
  created: number
  updated: number
  status: ChatStatus
}
/** 等待授权的操作。复测含 ref 和 title，自定义请求含完整的请求内容。 */
export type ProbeDetail = {
  model: string
  ref?: string
  title?: string
  purpose?: string
  body?: Record<string, unknown>
  headers?: Record<string, string>
}
export type ToolItem = {
  seq: number
  version: number
  kind: 'tool'
  deleted?: boolean
  call_id: string
  name: string
  args: Record<string, unknown>
  state: 'running' | 'waiting' | 'done' | 'failed' | 'denied'
  result?: string
  detail?: ProbeDetail
  /** 复测或自定义请求的记录编号。 */
  probe?: number
  note?: string
  outcome?: string
}
export type ChatItem =
  | ToolItem
  | {
      seq: number
      version: number
      kind: 'user' | 'text' | 'thinking' | 'error' | 'notice'
      deleted?: boolean
      text: string
    }
export type Chat = ChatSummary & {
  task: string
  auto: boolean
  model: string
  version: number
  items: ChatItem[]
}
export type Probe = {
  kind: 'retest' | 'request'
  ref?: string
  title: string
  before?: string
  status?: string
  note: string | null
  attempts: Attempt[]
}
