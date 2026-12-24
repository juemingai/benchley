import { useEffect, useState, type FormEvent } from 'react'
import { Ban, Check, CircleAlert, Clock, ShieldQuestion } from 'lucide-react'
import { api, type Chat, type Probe, type Task, type ToolItem } from './api'
import { Attempts, JsonView } from './Attempts'
import { complete, loadCredentials, saveCredentials } from './credentials'
import Drawer from './Drawer'
import { Busy, Button, ErrorNotice, labels } from './ui'
import type { ChatState } from './useChat'

const status = (value?: string) => labels[value as keyof typeof labels] ?? value ?? ''

function describe({ name, args }: ToolItem) {
  const text = (key: string) => (args[key] == null ? '' : String(args[key]))
  switch (name) {
    case 'read_case':
      return `查看用例 ${text('ref')}` + (args.request ? ` 第 ${text('request')} 次请求` : '')
    case 'search_cases':
      return `搜索原文「${text('query')}」`
    case 'read_alignment':
      return `对照基线 ${text('ref')}`
    case 'read_probe':
      return `查看复测记录 #${text('number')}`
    case 'retest_case':
      return `复测用例 ${text('ref')}`
    case 'send_request':
      return `发送请求：${text('purpose')}`
    case 'submit_report':
      return '提交解读报告'
    default:
      return name
  }
}

const states: Record<ToolItem['state'], string> = {
  running: '执行中',
  waiting: '等待确认',
  done: '已完成',
  failed: '未完成',
  denied: '已拒绝',
}

function StateIcon({ state }: { state: ToolItem['state'] }) {
  const icon = {
    running: <Busy />,
    waiting: <Clock size={15} />,
    done: <Check size={15} />,
    failed: <CircleAlert size={15} />,
    denied: <Ban size={15} />,
  }[state]
  return (
    <span className={'tool-state ' + state} role="img" aria-label={states[state]}>
      {icon}
    </span>
  )
}

/** 一次工具调用。折叠时说明做了什么，展开可查看参数和返回内容。 */
export function ToolLine({
  item,
  openProbe,
  openReport,
}: {
  item: ToolItem
  openProbe: (number: number) => void
  openReport: () => void
}) {
  const title = describe(item)
  const { probe, outcome, note, result, args } = item
  const hasArgs = Object.keys(args).length > 0
  return (
    <div className="tool-line">
      {hasArgs || result ? (
        <details>
          <summary>
            <StateIcon state={item.state} />
            <span>{title}</span>
          </summary>
          {hasArgs && <JsonView value={args} />}
          {result && <pre tabIndex={0}>{result}</pre>}
        </details>
      ) : (
        <p>
          <StateIcon state={item.state} />
          <span>{title}</span>
        </p>
      )}
      {probe != null && (
        <div className="tool-outcome">
          <span>
            {outcome && <strong>{status(outcome)}</strong>} {note}
          </span>
          <button className="link" onClick={() => openProbe(probe)}>
            查看请求与响应
          </button>
        </div>
      )}
      {item.name === 'submit_report' && item.state === 'done' && (
        <div className="tool-outcome">
          <button className="link" onClick={openReport}>
            查看报告
          </button>
        </div>
      )}
    </div>
  )
}

/** 复测或自定义请求的完整往返。 */
export function ProbeDetail({
  chat,
  number,
  close,
}: {
  chat: string
  number: number
  close: () => void
}) {
  const [data, setData] = useState<Probe>()
  const [error, setError] = useState('')
  useEffect(() => {
    const abort = new AbortController()
    api<Probe>(`chats/${chat}/probes/${number}`, undefined, abort.signal)
      .then(setData)
      .catch((e) => {
        if (!abort.signal.aborted) setError(e.message)
      })
    return () => abort.abort()
  }, [chat, number])
  const retest = data?.kind === 'retest'
  return (
    <Drawer
      close={close}
      head={<code>记录 #{number}</code>}
      title={data ? (retest ? `复测 ${data.ref}：${data.title}` : data.title) : '请求记录'}
      description={
        retest ? `原结果 ${status(data.before)} → 复测 ${status(data.status)}` : 'AI 发送的自定义请求'
      }
    >
      {error && <ErrorNotice error={error} />}
      {!data && !error && <p role="status">读取脱敏记录…</p>}
      {data?.note && <p className="explain">{data.note}</p>}
      {data && <Attempts attempts={data.attempts} />}
    </Drawer>
  )
}

/** 向被测平台发送请求前的确认。展示后端校验过的实际内容，一次处理全部待确认的操作。 */
export function Approval({
  chat,
  config,
  state,
}: {
  chat: Chat
  config: Task['config']
  state: ChatState
}) {
  const calls = chat.items.filter((i): i is ToolItem => i.kind === 'tool' && i.state === 'waiting')
  const [saved] = useState(() => loadCredentials(chat.task))
  const ready = complete(saved, config.header_names)
  const [editing, edit] = useState(!ready)
  const [key, setKey] = useState('')
  const [headers, setHeaders] = useState<Record<string, string>>({})
  const ids = calls.map((c) => c.call_id)

  async function approve(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const { submitter } = e.nativeEvent as SubmitEvent
    const remember = submitter instanceof HTMLButtonElement && submitter.value === 'always'
    const credentials = editing || !saved ? { api_key: key.trim(), headers } : saved
    // 后端接受后才保存，避免存下不完整的凭据。
    if ((await state.decide(ids, true, remember, credentials)) && credentials !== saved)
      saveCredentials(chat.task, credentials)
  }

  return (
    <form className="approval" onSubmit={approve} aria-labelledby="approval-title">
      <h3 id="approval-title">
        <ShieldQuestion size={18} aria-hidden />
        允许 AI 执行{calls.length > 1 ? `以下 ${calls.length} 项操作` : '以下操作'}？
      </h3>
      <ul>
        {calls.map(({ call_id, detail }) => (
          <li key={call_id}>
            {detail?.ref ? (
              <>
                <strong>
                  复测用例 {detail.ref}：{detail.title}
                </strong>
                <p className="caption">模型 {detail.model}。部分用例包含多次请求。</p>
              </>
            ) : (
              <>
                <strong>发送自定义请求：{detail?.purpose}</strong>
                <p className="caption">模型 {detail?.model}</p>
                <JsonView
                  value={{
                    ...(Object.keys(detail?.headers ?? {}).length ? { headers: detail?.headers } : {}),
                    body: detail?.body,
                  }}
                />
              </>
            )}
          </li>
        ))}
      </ul>
      <p className="caption">
        请求将携带你的 API Key 发送到 <strong>{config.base_url}</strong>，会产生费用。
      </p>
      <fieldset disabled={state.busy}>
        {editing ? (
          <div className="approval-fields">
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
            <p className="caption">
              保存在本浏览器，下次复测不用再填。
              {ready && (
                <button type="button" className="link" onClick={() => edit(false)}>
                  使用已保存的 Key
                </button>
              )}
            </p>
          </div>
        ) : (
          <p className="caption">
            使用本浏览器保存的 Key{' '}
            <button type="button" className="link" onClick={() => edit(true)}>
              更换
            </button>
          </p>
        )}
        <div className="actions start">
          <Button type="submit" size="sm" value="once">
            允许一次
          </Button>
          <Button type="submit" size="sm" variant="outline" value="always">
            本会话都允许
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => void state.decide(ids, false)}>
            拒绝
          </Button>
        </div>
        <p className="caption">选择「本会话都允许」后，每轮最多自动执行 10 次，超出后再次确认。</p>
      </fieldset>
    </form>
  )
}
