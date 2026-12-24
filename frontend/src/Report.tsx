import { useEffect, useState } from 'react'
import { ArrowLeft, ChevronRight, Square, SlidersHorizontal, ClipboardCheck } from 'lucide-react'
import {
  api,
  authTypes,
  fmtDate,
  ms,
  num,
  channels,
  protocols,
  sectionName,
  type Row,
  type Snapshot,
  type Result,
} from './api'
import AnalysisPanel, { Prompt, useAnalysis } from './Analysis'
import { Attempts, JsonView } from './Attempts'
import ChatPanel, { ChatButton } from './Chat'
import Drawer from './Drawer'
import { useChat } from './useChat'
import Alignment from './Alignment'
import Summary from './Summary'
import { Button, ErrorNotice, Status, StatusFilter, labels, Busy } from './ui'

function useTask(id: string) {
  const [data, setData] = useState<Snapshot>()
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    const abort = new AbortController()
    let sse: EventSource | undefined
    setError('')
    api<Snapshot>('tasks/' + id, undefined, abort.signal)
      .then((first) => {
        if (abort.signal.aborted) return
        setData(first)
        if (first.status !== 'running') return
        sse = new EventSource('/api/tasks/' + id + '/events?since=' + first.version)
        sse.onmessage = (event) => {
          const delta: Snapshot = JSON.parse(event.data)
          const edits = new Map(delta.cases.map((c) => [c.model + '/' + c.seq, c]))
          setData((prev) =>
            !prev || prev.version >= delta.version
              ? prev
              : {
                  ...delta,
                  cases: prev.cases.map((c) => edits.get(c.model + '/' + c.seq) ?? c),
                },
          )
          setError('')
          if (delta.status !== 'running') sse?.close()
        }
        sse.onerror = () => setError('进度连接中断，正在重新连接…')
        sse.onopen = () => setError('')
      })
      .catch((e) => {
        if (!abort.signal.aborted) setError(e.message)
      })
    return () => {
      abort.abort()
      sse?.close()
    }
  }, [id, retry])
  return { task: data, error, reload: () => setRetry(retry + 1) }
}

function Detail({ id, row, close }: { id: string; row: Row; close: () => void }) {
  const [result, setResult] = useState<Result>()
  const [error, setError] = useState('')
  useEffect(() => {
    const abort = new AbortController()
    api<Result>('tasks/' + id + '/cases/' + row.model + '/' + row.seq, undefined, abort.signal)
      .then(setResult)
      .catch((e) => {
        if (!abort.signal.aborted) setError(e.message)
      })
    return () => abort.abort()
  }, [id, row])
  return (
    <Drawer
      close={close}
      title={row.title}
      head={
        <>
          <Status state={row.status} />
          <code>{row.id}</code>
        </>
      }
      description={
        <>
          {row.dimension} · {row.group} · {row.severity} · {ms(row.duration_ms)}
        </>
      }
    >
      <div className="explain">
        <p>预期　{row.expected || '—'}</p>
        <p>
          判定　
          {row.status === 'passed' && row.verdict === 'WARN'
            ? '通过，存在偏差'
            : labels[row.status]}{' '}
          {row.note !== row.expected && row.note}
        </p>
        {result?.issues?.map(({ message }, i) => message !== row.note && <p key={i}>{message}</p>)}
      </div>
      {error ? (
        <ErrorNotice error={error} />
      ) : !result ? (
        <p role="status">读取脱敏记录…</p>
      ) : (
        <>
          {result.truncated && (
            <p className="caption" role="status">
              用例详情已截断，部分记录超过保存上限。
            </p>
          )}
          {Object.keys(result.metrics ?? {}).length > 0 && (
            <details>
              <summary>专项指标</summary>
              <JsonView value={result.metrics} />
            </details>
          )}
          {!!result.detail_rows?.length && (
            <details>
              <summary>专项明细</summary>
              <JsonView value={result.detail_rows} />
            </details>
          )}
          <Attempts attempts={result.attempts} />
        </>
      )}
    </Drawer>
  )
}

const finished = (r: Row) => r.requests !== undefined

function Cases({ id, rows }: { id: string; rows: Row[] }) {
  const [search, setSearch] = useState('')
  const [state, setState] = useState('')
  const [opened, open] = useState<Row>()
  const cases = rows.filter(
    (r) =>
      (!state || r.status === state) &&
      [r.param, r.id, r.title, r.group, r.dimension]
        .join(' ')
        .toLowerCase()
        .includes(search.trim().toLowerCase()),
  )
  return (
    <>
      <div className="tools">
        <input
          type="search"
          aria-label="搜索用例"
          placeholder="搜索用例、编号或参数…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <StatusFilter aria-label="用例状态" value={state} onChange={(e) => setState(e.target.value)}>
          <option value="">全部状态</option>
          {['running', 'passed', 'failed', 'error', 'skipped', 'na', 'waiting', 'interrupted'].map(
            (s) => (
              <option key={s} value={s}>
                {labels[s as Row['status']]}
              </option>
            ),
          )}
        </StatusFilter>
      </div>
      <div className="case-table">
        <div className="case-head">
          <span>测试用例 · {cases.length}</span>
          <span>状态</span>
          <span>耗时</span>
          <span>Token（入 / 出）</span>
        </div>
        {!cases.length && <div className="empty">没有符合条件的用例</div>}
        {cases.map((row) => (
          <button className="case-row" key={row.key} disabled={!finished(row)} onClick={() => open(row)}>
            <span>
              <b>{row.title}</b>
              <small>
                {row.id} · {row.group}
              </small>
            </span>
            <Status state={row.status} />
            <span>{ms(row.duration_ms)}</span>
            <span className="token-cell">
              <span>Token 入 / 出　</span>
              {num(row.input_tokens)} / {num(row.output_tokens)}
            </span>
            {finished(row) && <ChevronRight size={16} />}
          </button>
        ))}
      </div>
      {opened && <Detail id={id} row={opened} close={() => open(undefined)} />}
    </>
  )
}

export default function Report({ id }: { id: string }) {
  const { task, error, reload } = useTask(id)
  const [model, choose] = useState(0)
  const [tab, switchTab] = useState(0)
  const [stopping, setStopping] = useState(false)
  const [failure, setFailure] = useState('')
  const [cited, openCited] = useState<Row>()
  const analysis = useAnalysis(id)
  const chat = useChat(id)
  const [chatting, setChatting] = useState(false)
  // 对话中提交了新报告时刷新。
  const reports = chat.chat?.items.filter(
    (i) => i.kind === 'tool' && i.name === 'submit_report' && i.state === 'done',
  ).length
  const { load } = analysis
  useEffect(() => {
    if (reports) void load()
  }, [reports, load])
  function openTab(index: number) {
    switchTab(index)
    if (index === 3) void load()
  }
  async function interpret() {
    openTab(3)
    setChatting(true)
    await chat.create()
  }
  /** 把报告中的要点带入输入框，优先在生成这份报告的会话中继续。 */
  async function ask(text: string) {
    const source = analysis.data?.chat
    if (source && source !== chat.chat?.id && chat.chat?.status !== 'running') await chat.select(source)
    chat.runtime.thread.composer.setText(text)
    setChatting(true)
    requestAnimationFrame(() => document.querySelector<HTMLElement>('.chat textarea')?.focus())
  }
  async function stop() {
    if (!confirm('停止评测？已经完成的用例会保留，未完成的用例将中断。')) return
    setStopping(true)
    try {
      await api('tasks/' + id + '/stop', {})
      reload()
    } catch (e) {
      setFailure((e as Error).message)
    } finally {
      setStopping(false)
    }
  }
  if (!task)
    return error ? <ErrorNotice error={error} retry={reload} /> : <p role="status">正在读取任务…</p>
  const rows = task.cases.filter((r) => r.model === model)
  const openCase = (m: number, seq: number) =>
    openCited(task.cases.find((c) => c.model === m && c.seq === seq))
  const { config, models, status } = task
  const done = task.cases.filter(finished).length
  const percent = Math.floor((100 * done) / task.cases.length)
  const applicable = task.cases.filter((r) => r.applicable).length
  return (
    <section className={'report' + (tab === 2 ? ' wide' : '') + (chatting ? ' chatting' : '')}>
      <a href="#history" className="subtle-link mb-5">
        <ArrowLeft size={16} />
        历史任务
      </a>
      <div className="sectionhead">
        <h1>{config.provider}</h1>
        {status === 'running' && (
          <Button size="sm" variant="outline" disabled={stopping} onClick={stop}>
            {stopping ? <Busy /> : <Square size={13} />}停止测试
          </Button>
        )}
      </div>
      <p className="caption">
        {protocols[config.protocol]} · {models.length} 个模型 · {fmtDate(task.created)}
      </p>
      {(error || failure) && (
        <ErrorNotice
          error={error || failure}
          retry={() => {
            setFailure('')
            reload()
          }}
        />
      )}
      <div className="panel progress-panel">
        <div className="sectionhead">
          <Status state={status} task />
          <span aria-live="polite" aria-atomic="true">
            已处理 {done} / {task.cases.length} 条　<b>{percent}%</b>
          </span>
        </div>
        <progress max={task.cases.length} value={done} aria-label="整体评测进度" />
        {applicable < task.cases.length && (
          <p className="coverage">
            适用 {applicable} 条 · 不适用 {task.cases.length - applicable}{' '}
            条，后者不发起请求、不计入通过率。
          </p>
        )}
        {task.message && <p className="caption">{task.message}</p>}
        <details>
          <summary>
            <SlidersHorizontal size={15} />
            测试配置
          </summary>
          <dl className="settings">
            {Object.entries({
              请求地址: config.base_url,
              官网: config.website || '未填写',
              认证字段: authTypes[config.auth],
              推理等级: config.effort,
              模型渠道: config.channel ? channels[config.channel] : '未选择',
              测试项目: config.sections?.map(sectionName).join('、') ?? '全部项目',
              响应方式: (config.stream ?? true) ? '流式' : '同步',
              重复轮数: (config.repeat ?? 1) + ' 轮',
              自定义请求头: config.header_names.join('、') || '无',
              结束时间: task.ended ? fmtDate(task.ended) : '—',
            }).map(([k, v]) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
        </details>
      </div>
      <div className="report-head">
        <h2>
          <ClipboardCheck size={19} />
          测试报告
        </h2>
        <select aria-label="查看模型" value={model} onChange={(e) => choose(+e.target.value)}>
          {models.map((m, i) => (
            <option key={m} value={i}>
              {m}（{task.cases.filter((c) => c.model === i && finished(c)).length}/{rows.length}）
            </option>
          ))}
        </select>
      </div>
      <div className="panel results">
        <div className="tabs">
          {['测试明细', '测试汇总', '参数对齐', '报告解读'].map((text, i) => (
            <button key={text} aria-pressed={i === tab} onClick={() => openTab(i)}>
              {text}
            </button>
          ))}
        </div>
        {tab === 1 ? (
          <Summary
            key={model}
            task={task}
            model={model}
            analysis={analysis}
            openCase={openCase}
            openAnalysis={() => openTab(3)}
          />
        ) : tab === 3 ? (
          <AnalysisPanel
            id={id}
            taskStatus={status}
            analysis={analysis}
            chat={chat}
            open={openCase}
            openChat={() => setChatting(true)}
            generate={interpret}
            ask={ask}
          />
        ) : tab === 2 ? (
          <Alignment key={model} task={task} model={model} openCase={openCase} />
        ) : (
          <Cases key={model} id={id} rows={rows} />
        )}
      </div>
      {cited && <Detail id={id} row={cited} close={() => openCited(undefined)} />}
      {status === 'completed' && analysis.data && !analysis.data.result && chat.list?.length === 0 && (
        <Prompt id={id} generate={interpret} />
      )}
      {status !== 'running' &&
        (chatting ? (
          <ChatPanel
            state={chat}
            config={config}
            close={() => setChatting(false)}
            generate={interpret}
            openReport={() => openTab(3)}
          />
        ) : (
          <ChatButton status={chat.chat?.status} open={() => setChatting(true)} />
        ))}
    </section>
  )
}
