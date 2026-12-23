import { useCallback, useEffect, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { Download, Sparkles } from 'lucide-react'
import { api, fmtDate, verdicts, type Analysis, type Interpretation } from './api'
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
  async function generate() {
    try {
      setData(await api<Analysis>('tasks/' + id + '/analysis', {}))
      setError('')
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return { data, error, load, generate }
}

/** 选择模型并确认发送数据，弹窗和解读页共用。 */
function Start({ generate, label }: { generate: () => void; label: string }) {
  const { data, error, load } = useModelSettings()
  if (error) return <ErrorNotice error={error} retry={load} />
  if (!data) return <p role="status">正在读取模型配置…</p>
  if (!data.reader)
    return (
      <p>
        还没有可用的解读模型，请先到 <a href="#settings">设置</a> 中接入。
      </p>
    )
  return (
    <>
      <ReaderSelect settings={data} onSaved={load} />
      <p className="caption">
        脱敏后的用例结果和部分响应原文会发送给该模型，并产生费用。建议不要用被测平台解读它自己。
      </p>
      <div className="actions start">
        <Button onClick={generate}>
          <Sparkles size={16} />
          {label}
        </Button>
      </div>
    </>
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
    </>
  )
}

export default function AnalysisPanel({
  id,
  taskStatus,
  analysis,
  open,
}: {
  id: string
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
              <Start label="重新生成解读" generate={generate} />
            </details>
          ) : (
            <Start label="生成解读报告" generate={generate} />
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
