import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Check, ChevronRight, Minus, Sparkles, TriangleAlert, X } from 'lucide-react'
import {
  api,
  fmtDate,
  ms,
  num,
  sectionName,
  verdicts,
  PARAM_SECTION,
  type CheckState,
  type Interpretation,
  type Row,
  type Scorecard,
  type Snapshot,
} from './api'
import type { useAnalysis } from './Analysis'
import { Button, ErrorNotice } from './ui'

const REFRESH_MS = 2000
const stateNames: Record<CheckState, string> = {
  pass: '通过',
  partial: '部分通过',
  fail: '未通过',
  na: '不计分',
}
const icons = { pass: Check, partial: TriangleAlert, fail: X, na: Minus }
const finished = (r: Row) => r.requests !== undefined

/** 运行中随完成进度刷新，两次请求至少间隔 2 秒，刷新时保留上一次的内容。 */
function useScorecard(task: Snapshot, model: number, done: number) {
  const [data, setData] = useState<Scorecard>()
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const last = useRef(0)
  const { id, status } = task
  useEffect(() => {
    const abort = new AbortController()
    const timer = window.setTimeout(
      () => {
        last.current = Date.now()
        api<Scorecard>('tasks/' + id + '/scorecard/' + model, undefined, abort.signal)
          .then((next) => {
            setData(next)
            setError('')
          })
          .catch((e) => {
            if (!abort.signal.aborted) setError(e.message)
          })
      },
      Math.max(0, last.current + REFRESH_MS - Date.now()),
    )
    return () => {
      clearTimeout(timer)
      abort.abort()
    }
  }, [id, model, status, done, retry])
  return { data, error, reload: () => setRetry(retry + 1) }
}

function StateIcon({ state }: { state: CheckState }) {
  const Icon = icons[state]
  return (
    <span className={'state-icon ' + state} title={stateNames[state]}>
      <Icon size={12} strokeWidth={2.5} aria-hidden />
      <span className="sr-only">{stateNames[state]}</span>
    </span>
  )
}

function Card({
  title,
  aside,
  className = '',
  children,
}: {
  title: string
  aside?: ReactNode
  className?: string
  children: ReactNode
}) {
  return (
    <section className={'card ' + className}>
      <div className="card-head">
        <h3>{title}</h3>
        {aside && <span>{aside}</span>}
      </div>
      {children}
    </section>
  )
}

function Segments({ states }: { states: CheckState[] }) {
  return (
    <div className="segments" aria-hidden>
      {states.map((state, i) => (
        <i key={i} className={state} />
      ))}
    </div>
  )
}

const Facts = ({ items }: { items: [string, ReactNode][] }) => (
  <dl className="fact-list">
    {items.map(([name, value]) => (
      <div key={name}>
        <dt>{name}</dt>
        <dd>{value}</dd>
      </div>
    ))}
  </dl>
)

/** 一条检测结果。有详情时可点击打开。 */
function CheckRow({
  item,
  open,
}: {
  item: {
    name: string
    note: string
    state: CheckState
    seq: number | null
    description?: string
    score?: number | null
  }
  open: (seq: number) => void
}) {
  const { seq, score } = item
  return (
    <li>
      <button className="check-row" disabled={seq == null} onClick={() => seq != null && open(seq)}>
        <StateIcon state={item.state} />
        <span className="check-text">
          <b>{item.name}</b>
          {item.description && <small>{item.description}</small>}
          {item.note && (
            <span className={'check-note ' + item.state} title={item.note}>
              {item.note}
            </span>
          )}
        </span>
        {score !== undefined && (
          <span className="check-score">{score == null ? '—' : <b>{score}</b>}</span>
        )}
      </button>
    </li>
  )
}

function Overview({
  card,
  task,
  rows,
  result,
}: {
  card: Scorecard
  task: Snapshot
  rows: Row[]
  result?: Interpretation | null
}) {
  const { conclusion, counts } = card
  const states = card.sections.flatMap((s) => s.items.filter((i) => i.score != null).map((i) => i.state))
  const overall = card.rates[0]
  const requests = rows.reduce((sum, r) => sum + (r.requests ?? 0), 0)
  const rounds = task.config.repeat ?? 1
  const signals: [string, string][] = [
    ['响应模型', card.response_model ?? '—'],
    ['渠道（按签名推断）', card.channel === '—' ? '无签名样本' : card.channel],
    ['延迟', ms(card.stream_latency_ms)],
    ['Token / 秒', card.tokens_per_second?.toFixed(1) ?? '—'],
  ]
  return (
    <section className="card overview" aria-label="评分总览">
      <div>
        <span className="caption-label">{card.complete ? '总分' : '暂定总分'}</span>
        <p className="total">
          <b>{card.total ?? '—'}</b> / 100
        </p>
        <Segments states={states} />
        <p className="legend">
          {(['pass', 'partial', 'fail'] as const).map((state) => (
            <span key={state} className={state}>
              {stateNames[state]} {counts[state]}
            </span>
          ))}
        </p>
      </div>
      <div>
        <span className="caption-label">判定结论</span>
        <p className={'conclusion ' + conclusion.tone}>{conclusion.label}</p>
        <p className="conclusion-text">{conclusion.text}</p>
        <p className="chip">
          {result
            ? 'AI 解读：' + verdicts[result.verdict]
            : overall
              ? `用例通过率 ${overall.rate}（${overall.passed} / ${overall.assessed}）`
              : '暂无计分用例'}
        </p>
      </div>
      <dl className="signals">
        {signals.map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <p className="overview-meta">
        {task.config.base_url?.replace(/^https?:\/\//, '')} · {fmtDate(task.created)} · 用例{' '}
        {rows.length} 条 · 请求 {num(requests)} 次{rounds > 1 && ` · 重复 ${rounds} 轮`} · 延迟与 Token /
        秒取流式响应中位数
      </p>
    </section>
  )
}

function Attribution({
  data,
  open,
}: {
  data: NonNullable<Scorecard['attribution']>
  open: (seq: number) => void
}) {
  const { seq } = data
  const badge = { pass: '与声称一致', partial: '待确认', fail: '与声称不一致', na: '未计分' }[data.state]
  return (
    <Card title={data.title} aside={data.caption} className="attribution">
      <div className="attribution-body">
        <div>
          <ul className="bars">
            {data.bars.map((bar) => (
              <li key={bar.name} className={bar.claimed ? 'claimed' : ''}>
                <span>
                  <code>{bar.name}</code>
                  {bar.claimed && <em>声称型号</em>}
                </span>
                <span className="track" aria-hidden>
                  <i style={{ width: bar.percent + '%' }} />
                </span>
                <b>{bar.percent}%</b>
              </li>
            ))}
          </ul>
          <p className={'alert ' + data.state}>
            <StateIcon state={data.state} />
            <span>{data.note}</span>
          </p>
          {seq != null && (
            <button className="text-link" onClick={() => open(seq)}>
              查看原始记录 <ChevronRight size={14} />
            </button>
          )}
        </div>
        <div>
          <span className={'badge ' + data.state}>{badge}</span>
          <Facts items={data.facts} />
        </div>
      </div>
    </Card>
  )
}

function Usage({ card, rows }: { card: Scorecard; rows: Row[] }) {
  const total = (
    key: 'input_tokens' | 'output_tokens' | 'cache_read_input_tokens' | 'cache_creation_input_tokens',
  ) => (rows.some((r) => r[key] != null) ? num(rows.reduce((v, r) => v + (r[key] ?? 0), 0)) : '—')
  const timings = rows.flatMap((r) => r.latencies ?? [])
  function p50(i: number) {
    const samples = timings
      .map((entry) => entry[i])
      .filter((v): v is number => v != null)
      .sort((a, b) => a - b)
    return ms(samples[Math.ceil(samples.length / 2) - 1])
  }
  const http = (
    [
      ['ok', '2xx'],
      ['client_error', '4xx'],
      ['limited', '限流'],
      ['server_error', '5xx'],
      ['other', '其他'],
      ['incomplete', '未完成'],
    ] as const
  )
    .filter(([key]) => card.http[key])
    .map(([key, name]) => `${name} ${num(card.http[key])}`)
  const { concurrency } = card
  return (
    <Card title="请求与用量">
      <Facts
        items={[
          ['输入 Token', total('input_tokens')],
          ['输出 Token', total('output_tokens')],
          ['缓存写入 Token', total('cache_creation_input_tokens')],
          ['缓存读取 Token', total('cache_read_input_tokens')],
          ['首包 P50', p50(0)],
          ['首字 P50', p50(1)],
          ['总耗时 P50', p50(2)],
          ['HTTP 状态', http.join(' · ') || '—'],
          ...(concurrency
            ? ([
                [
                  '最大稳定并发',
                  concurrency.stable +
                    (/^\d+$/.test(concurrency.limited) ? `（${concurrency.limited} 并发时限流）` : ''),
                ],
              ] as [string, string][])
            : []),
        ]}
      />
      <p className="caption">
        总耗时统计全部成功的生成请求，首包和首字仅统计流式响应。4xx 多为非法参数用例的预期拒绝。
      </p>
    </Card>
  )
}

const digests = [
  ['risks', 'P0 风险'],
  ['usable', '可放心使用的能力'],
  ['advice', '接入建议'],
] as const

export default function Summary({
  task,
  model,
  analysis,
  openCase,
  openAnalysis,
}: {
  task: Snapshot
  model: number
  analysis: ReturnType<typeof useAnalysis>
  openCase: (model: number, seq: number) => void
  openAnalysis: () => void
}) {
  const rows = task.cases.filter((r) => r.model === model)
  const { data: card, error, reload } = useScorecard(task, model, rows.filter(finished).length)
  if (!card)
    return error ? (
      <ErrorNotice error={error} retry={reload} />
    ) : (
      <p className="empty" role="status">
        正在汇总结果…
      </p>
    )
  const open = (seq: number) => openCase(model, seq)
  const result = analysis.data?.result
  const { cache, params } = card
  const scored = card.sections.flatMap((s) => s.items).filter((i) => i.score != null).length
  return (
    <div className="summary">
      {error && <ErrorNotice error={error} retry={reload} />}
      <Overview card={card} task={task} rows={rows} result={result} />

      {card.sections.length > 0 && (
        <Card title="检测项" aside={`${scored} 项计分，每项满分 10 分`}>
          <div className="check-sections">
            {card.sections.map((section) => (
              <section key={section.name}>
                <div className="check-title">
                  <h4>{section.name}</h4>
                  <span>{section.full ? `${section.score} / ${section.full}` : '—'}</span>
                </div>
                <Segments states={section.items.filter((i) => i.score != null).map((i) => i.state)} />
                <ul>
                  {section.items.map((item) => (
                    <CheckRow key={item.name} item={item} open={open} />
                  ))}
                </ul>
              </section>
            ))}
          </div>
          <p className="caption">
            {'通过得满分，存在偏差得一半，未通过或异常不得分。重复执行时逐轮计分，多次采样的项目按合格次数计分。' +
              '仅供参考、跳过和未运行的项目不计分。总分为各项得分折算的百分制，不含缓存命中率和参数对齐测试。'}
          </p>
        </Card>
      )}

      {card.attribution && <Attribution data={card.attribution} open={open} />}

      {cache && (
        <Card title="缓存命中率" aside={`通过 ${cache.passed} / ${cache.assessed} 条用例`}>
          <ul className="cache-list">
            {cache.items.map((item) => (
              <CheckRow key={item.name} item={item} open={open} />
            ))}
          </ul>
        </Card>
      )}

      {params && (
        <Card
          title={sectionName(PARAM_SECTION)}
          aside={`通过 ${params.passed} / ${params.assessed} · ${params.rate}`}
        >
          <ul className="param-facts">
            {params.facts.map((fact) => (
              <li key={fact.name}>
                <StateIcon state={fact.state} />
                {fact.name}
                <b>{fact.value}</b>
              </li>
            ))}
          </ul>
          {params.unsupported.length > 0 && (
            <div className="unsupported">
              <h4>平台不支持的参数（返回 4xx）</h4>
              {params.unsupported.map((item) => (
                <button key={item.seq} className="ref" onClick={() => open(item.seq)}>
                  {item.title}
                </button>
              ))}
            </div>
          )}
        </Card>
      )}

      <div className="card-pair">
        <Card title="检测通过率">
          <table>
            <thead>
              <tr>
                <th scope="col">范围</th>
                <th scope="col">通过</th>
                <th scope="col">通过率</th>
              </tr>
            </thead>
            <tbody>
              {card.rates.map((rate) => (
                <tr key={rate.name}>
                  <th scope="row">{rate.name}</th>
                  <td>
                    {rate.passed} / {rate.assessed}
                  </td>
                  <td>{rate.rate}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!card.rates.length && <p className="empty">暂无计分用例</p>}
          <p className="caption">
            通过率 = 通过数 ÷（通过数 + 未通过数 + 异常数），存在偏差的用例计为通过。
          </p>
        </Card>
        <Usage card={card} rows={rows} />
      </div>

      <Card
        title="报告解读"
        aside={
          <Button variant="outline" size="sm" onClick={openAnalysis}>
            {result ? '查看完整解读' : '前往解读'}
          </Button>
        }
      >
        {result ? (
          <>
            <div className="digests">
              {digests.map(([key, title]) => (
                <section key={key}>
                  <h4>{title}</h4>
                  {!result[key].length && <p className="caption">无</p>}
                  <ul>
                    {result[key].map((point, i) => (
                      <li key={i}>
                        {point.lead}
                        <span className="block">
                          {point.refs.map((ref) => {
                            const row = result.cases[ref]
                            return (
                              <button
                                key={ref}
                                className="ref"
                                title={row.title}
                                onClick={() => openCase(row.model, row.seq)}
                              >
                                {ref}
                              </button>
                            )
                          })}
                        </span>
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
            </div>
            <p className="caption">
              AI 生成，请结合原始记录复核。{task.models.length > 1 && '解读覆盖本任务的全部模型。'}
            </p>
          </>
        ) : (
          <p className="caption">
            <Sparkles size={14} className="inline" aria-hidden />{' '}
            {task.status === 'running'
              ? '测试结束后，可由 AI 总结风险、可用能力和接入建议。'
              : '尚未生成解读。生成后，这里会显示风险、可用能力和接入建议的要点。'}
          </p>
        )}
      </Card>
    </div>
  )
}
