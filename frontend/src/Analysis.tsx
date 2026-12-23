import { useCallback, useEffect, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { Download, Sparkles } from 'lucide-react'
import {
  api,
  fmtDate,
  verdicts,
  type Analysis,
  type Interpretation,
  type Retest,
  type Task,
} from './api'
import ReaderSelect, { useModelSettings } from './ReaderSelect'
import { Busy, Button, ErrorNotice } from './ui'

const sections = [
  ['replacement', '能否替代官方端点'],
  ['risks', 'P0 风险'],
  ['usable', '可放心使用的能力'],
  ['advice', '接入建议'],
] as const

export function useAnalysis(id: string) {
  const [data, setData] = useState<Analysis>()
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    try {
      setData(await api<Analysis>('tasks/' + id + '/analysis'))
      setError('')
    } catch (e) {
      setError((e as Error).message)
    }
  }, [id])
  useEffect(() => {
    void load()
  }, [load])
  const running = data?.status === 'running'
  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(load, 1500)
    return () => clearInterval(timer)
  }, [running, load])
  async function generate(retest?: Retest) {
    try {
      setData(await api<Analysis>('tasks/' + id + '/analysis', retest ? { retest } : {}))
      setError('')
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return { data, error, load, generate }
}

/** 选择模型并确认发送数据，弹窗和解读页共用。 */
function Start({
  config,
  generate,
  label,
}: {
  config: Task['config']
  generate: (retest?: Retest) => void
  label: string
}) {
  const { data, error, load } = useModelSettings()
  const [retest, allowRetest] = useState(false)
  const [key, setKey] = useState('')
  const [headers, setHeaders] = useState<Record<string, string>>({})
  if (error) return <ErrorNotice error={error} retry={load} />
  if (!data) return <p role="status">正在读取模型配置…</p>
  if (!data.reader)
    return (
      <p>
        还没有可用的解读模型，请先到 <a href="#settings">设置</a> 中接入。
      </p>
    )
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        generate(retest ? { api_key: key, headers } : undefined)
        setKey('')
        setHeaders({})
      }}
    >
      <ReaderSelect settings={data} onSaved={load} />
      <p className="caption">
        AI
        会逐条打开可疑用例的原始记录核对，可疑用例越多，耗时和费用越高。脱敏后的用例结果和响应原文会发送给该模型，并产生费用。建议不要用被测平台解读它自己。
      </p>
      <label className="retest">
        <input type="checkbox" checked={retest} onChange={(e) => allowRetest(e.target.checked)} />
        允许 AI 复测可疑用例
      </label>
      {retest && (
        <>
          <div className="fields">
            <label>
              {config.provider} 的 API Key
              <input
                type="password"
                autoComplete="off"
                required
                value={key}
                onChange={(e) => setKey(e.target.value)}
              />
            </label>
            {config.header_names.map((name) => (
              <label key={name}>
                请求头 {name}
                <input
                  type="password"
                  autoComplete="off"
                  required
                  value={headers[name] ?? ''}
                  onChange={(e) => setHeaders({ ...headers, [name]: e.target.value })}
                />
              </label>
            ))}
          </div>
          <p className="caption">
            凭据会发送到 <strong>{config.base_url}</strong>，请确认地址无误。最多复测 8
            次，会产生费用。凭据只用于本次解读，不会保存。
          </p>
        </>
      )}
      <div className="actions start">
        <Button type="submit">
          <Sparkles size={16} />
          {label}
        </Button>
      </div>
    </form>
  )
}

/** 测试全部结束后提醒一次，是否生成由用户决定。 */
export function Prompt({
  id,
  config,
  generate,
}: {
  id: string
  config: Task['config']
  generate: (retest?: Retest) => void
}) {
  const key = 'benchley-analysis-asked-' + id
  const [open, setOpen] = useState(() => {
    try {
      return !localStorage.getItem(key)
    } catch {
      return true
    }
  })
  function close() {
    try {
      localStorage.setItem(key, '1')
    } catch {
      // 存储不可用时，仅本次关闭。
    }
    setOpen(false)
  }
  return (
    <Dialog.Root open={open} onOpenChange={(next) => !next && close()}>
      <Dialog.Portal>
        <Dialog.Overlay className="overlay" />
        <Dialog.Content className="modal">
          <Dialog.Title>测试已完成，是否生成解读报告？</Dialog.Title>
          <Dialog.Description className="caption">
            由 AI 以测试工程师视角总结能否接入、P0 风险和接入建议。
          </Dialog.Description>
          <Start
            config={config}
            label="生成解读报告"
            generate={(retest) => {
              close()
              generate(retest)
            }}
          />
          <div className="actions">
            <Button variant="ghost" onClick={close}>
              暂不生成
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

const states: Record<string, string> = {
  passed: '通过',
  failed: '未通过',
  error: '异常',
  skipped: '跳过',
  na: '不适用',
}

/** 列出 AI 实际核对过的用例，便于判断结论是否有原文支撑。 */
function Review({ review }: { review: NonNullable<Interpretation['review']> }) {
  return (
    <section className="points">
      <h3>复核记录</h3>
      {review.unread.length > 0 && (
        <p className="warn">以下高风险用例未核对原文，请人工复核：{review.unread.join('、')}</p>
      )}
      <details>
        <summary>AI 打开原始记录核对了 {review.read.length} 条用例</summary>
        <p className="caption">{review.read.join('、') || '无'}</p>
      </details>
      {review.retests.length > 0 && (
        <ul>
          {review.retests.map((r, i) => (
            <li key={i}>
              <strong>
                复测 {r.ref}：{states[r.before] ?? r.before} → {states[r.status] ?? r.status}
              </strong>
              <p>{r.note}</p>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function Result({
  result,
  open,
}: {
  result: Interpretation
  open: (model: number, seq: number) => void
}) {
  return (
    <>
      <div className={'verdict ' + result.verdict}>
        <strong>{verdicts[result.verdict]}</strong>
        <p>{result.summary}</p>
      </div>
      {sections.map(([key, title]) => (
        <section key={key} className="points">
          <h3>{title}</h3>
          {!result[key].length && <p className="caption">无</p>}
          <ul>
            {result[key].map((point, i) => (
              <li key={i}>
                <strong>{point.lead}</strong>
                <p>{point.detail}</p>
                {point.refs.map((ref) => {
                  const row = result.cases[ref]
                  return (
                    <button
                      key={ref}
                      className="ref"
                      title={row.title}
                      onClick={() => open(row.model, row.seq)}
                    >
                      {ref}
                    </button>
                  )
                })}
              </li>
            ))}
          </ul>
        </section>
      ))}
      {result.review && <Review review={result.review} />}
    </>
  )
}

export default function AnalysisPanel({
  id,
  config,
  taskStatus,
  analysis,
  open,
}: {
  id: string
  config: Task['config']
  taskStatus: string
  analysis: ReturnType<typeof useAnalysis>
  open: (model: number, seq: number) => void
}) {
  const { data, error, load, generate } = analysis
  if (taskStatus === 'running') return <div className="empty">测试结束后可生成解读报告</div>
  if (!data) return error ? <ErrorNotice error={error} retry={load} /> : <p role="status">读取中…</p>
  const { result } = data
  return (
    <div className="analysis">
      {error && <ErrorNotice error={error} retry={load} />}
      {taskStatus !== 'completed' && <p className="caption">本任务未正常完成，解读只基于已有结果。</p>}
      {data.status === 'running' ? (
        <p className="explain" role="status">
          <Busy /> {data.progress || '正在生成解读'}
        </p>
      ) : (
        <>
          {data.status === 'failed' && (
            <ErrorNotice error={data.error + (result ? '（下方仍为上一次的解读）' : '')} />
          )}
          {result ? (
            <details>
              <summary>重新生成</summary>
              <Start config={config} label="重新生成解读" generate={generate} />
            </details>
          ) : (
            <Start config={config} label="生成解读报告" generate={generate} />
          )}
        </>
      )}
      {result && (
        <>
          <div className="analysis-head">
            <p className="caption">
              {data.model}
              {data.status === 'completed' && data.updated ? ' · ' + fmtDate(data.updated) : ''} · AI
              生成，请结合原始记录复核
            </p>
            <Button variant="outline" size="sm" asChild>
              <a href={'/api/tasks/' + id + '/analysis/report.html'} download>
                <Download size={15} />
                下载 HTML 报告
              </a>
            </Button>
          </div>
          <Result result={result} open={open} />
        </>
      )}
    </div>
  )
}
