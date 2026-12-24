import { useCallback, useEffect, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { Download, MessageCircle, Sparkles } from 'lucide-react'
import { api, fmtDate, verdicts, type Analysis, type Interpretation } from './api'
import { ReaderGate } from './ReaderSelect'
import type { ChatState } from './useChat'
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
  return { data, error, load }
}

/** 选择模型并确认发送数据，弹窗和解读页共用。 */
function Start({ generate, label }: { generate: () => void; label: string }) {
  return (
    <ReaderGate>
      <p className="caption">
        AI
        会在新会话中逐条核对可疑用例的原始记录，完成后提交报告。可疑用例越多，耗时和费用越高。脱敏后的用例结果和响应原文会发送给该模型。建议不要用被测平台解读它自己。
      </p>
      <div className="actions start">
        <Button onClick={generate}>
          <Sparkles size={16} />
          {label}
        </Button>
      </div>
    </ReaderGate>
  )
}

/** 测试全部结束后提醒一次，是否生成由用户决定。 */
export function Prompt({ id, generate }: { id: string; generate: () => void }) {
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
            label="生成解读报告"
            generate={() => {
              close()
              generate()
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
  ask,
}: {
  result: Interpretation
  open: (model: number, seq: number) => void
  ask: (text: string) => void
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
                <button
                  className="subtle-link ask"
                  aria-label={'追问：' + point.lead}
                  onClick={() =>
                    ask(
                      `关于「${point.lead}」` +
                        (point.refs.length ? `（${point.refs.join('、')}）` : '') +
                        '：',
                    )
                  }
                >
                  <MessageCircle size={14} aria-hidden />
                  追问
                </button>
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
  taskStatus,
  analysis,
  chat,
  open,
  openChat,
  generate,
  ask,
}: {
  id: string
  taskStatus: string
  analysis: ReturnType<typeof useAnalysis>
  chat: ChatState
  open: (model: number, seq: number) => void
  openChat: () => void
  generate: () => void
  ask: (text: string) => void
}) {
  const { data, error, load } = analysis
  if (taskStatus === 'running') return <div className="empty">测试结束后可生成解读报告</div>
  if (!data) return error ? <ErrorNotice error={error} retry={load} /> : <p role="status">读取中…</p>
  const { result } = data
  const status = chat.busy ? 'running' : chat.chat?.status
  const source = data.chat && chat.list?.find((c) => c.id === data.chat)
  return (
    <div className="analysis">
      {error && <ErrorNotice error={error} retry={load} />}
      {taskStatus !== 'completed' && <p className="caption">本任务未正常完成，解读只基于已有结果。</p>}
      {status === 'running' || status === 'waiting' ? (
        <div className="explain chat-state">
          <span role="status">
            {status === 'running' ? (
              <>
                <Busy /> AI 正在处理，可在对话中查看进度
              </>
            ) : (
              'AI 请求向被测平台发送请求，等待你确认'
            )}
          </span>
          <Button variant="outline" size="sm" onClick={openChat}>
            打开对话
          </Button>
        </div>
      ) : result ? (
        <details>
          <summary>重新生成</summary>
          <Start label="重新生成解读" generate={generate} />
        </details>
      ) : (
        <Start label="生成解读报告" generate={generate} />
      )}
      {result && (
        <>
          <div className="analysis-head">
            <p className="caption">
              {data.model}
              {data.updated ? ' · ' + fmtDate(data.updated) : ''}
              {source && (
                <>
                  {' · 来自会话 '}
                  <button
                    className="link"
                    onClick={() => {
                      void chat.select(source.id)
                      openChat()
                    }}
                  >
                    {source.title}
                  </button>
                </>
              )}{' '}
              · AI 生成，请结合原始记录复核
            </p>
            <Button variant="outline" size="sm" asChild>
              <a href={'/api/tasks/' + id + '/analysis/report.html'} download>
                <Download size={15} />
                下载 HTML 报告
              </a>
            </Button>
          </div>
          <Result result={result} open={open} ask={ask} />
        </>
      )}
    </div>
  )
}
