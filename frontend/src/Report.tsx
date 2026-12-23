import { useEffect, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { ArrowLeft, ChevronRight, X, Square, SlidersHorizontal, ClipboardCheck } from 'lucide-react'
import {
  api,
  authTypes,
  fmtDate,
  ms,
  num,
  protocols,
  sectionName,
  PARAM_SECTION,
  type Row,
  type Snapshot,
  type Result,
} from './api'
import AnalysisPanel, { Prompt, useAnalysis } from './Analysis'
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

function JsonView({ value, truncated }: { value: unknown; truncated?: boolean }) {
  const [expanded, setExpanded] = useState(false)
  const source = typeof value === 'string' ? value : JSON.stringify(value ?? null, null, 2)
  const large = source.length > 12000
  return (
    <>
      {large && (
        <Button className="mt-3" variant="outline" size="sm" onClick={() => setExpanded(!expanded)}>
          {expanded
            ? '收起原文'
            : (truncated ? '展开已保存内容' : '展开完整内容') + '（' + num(source.length) + ' 字符）'}
        </Button>
      )}
      <pre tabIndex={0}>{large && !expanded ? source.slice(0, 12000) + '…' : source}</pre>
    </>
  )
}
function Detail({ id, row, close }: { id: string; row: Row; close: () => void }) {
  const [opener] = useState(() => document.activeElement)
  const [result, setResult] = useState<Result>()
  const [error, setError] = useState('')
  const [round, changeRound] = useState(0)
  const [tab, setTab] = useState(0)
  useEffect(() => {
    const abort = new AbortController()
    api<Result>('tasks/' + id + '/cases/' + row.model + '/' + row.seq, undefined, abort.signal)
      .then(setResult)
      .catch((e) => {
        if (!abort.signal.aborted) setError(e.message)
      })
    return () => abort.abort()
  }, [id, row])
  const a = result?.attempts[round]
  return (
    <Dialog.Root open onOpenChange={(open) => !open && close()}>
      <Dialog.Portal>
        <Dialog.Overlay className="overlay" />
        <Dialog.Content
          className="drawer"
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            if (opener instanceof HTMLElement) opener.focus({ preventScroll: true })
          }}
        >
          <div className="sectionhead drawer-top">
            <span className="flex gap-3 items-center">
              <Status state={row.status} />
              <code>{row.id}</code>
            </span>
            <Dialog.Close asChild>
              <Button size="icon" variant="ghost" aria-label="关闭详情">
                <X size={20} />
              </Button>
            </Dialog.Close>
          </div>
          <Dialog.Title>{row.title}</Dialog.Title>
          <Dialog.Description className="caption">
            {row.dimension} · {row.group} · {row.severity} · {ms(row.duration_ms)}
          </Dialog.Description>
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
              {a && (
                <>
                  <div className="sectionhead mt-6">
                    <h3>请求记录</h3>
                    <span>{result.attempts.length} 次请求</span>
                  </div>
                  <select
                    className="w-full mt-3"
                    aria-label="选择请求"
                    value={round}
                    onChange={(e) => changeRound(+e.target.value)}
                  >
                    {result.attempts.map((entry, i) => (
                      <option key={i} value={i}>
                        第 {entry.round} 次{entry.retry ? ' · 重试 ' + entry.retry : ''}
                        {entry.truncated && ' · 已截断'}
                        {entry.status ? ' · HTTP ' + entry.status : ' · 连接异常'}
                        {entry.label && ' · ' + entry.label}
                        {!entry.truncated && ' · ' + ms(entry.latency_ms)}
                      </option>
                    ))}
                  </select>
                  {a.truncated && (
                    <p className="explain" role="status">
                      <strong>请求记录已截断</strong>
                      {a.raw_bytes != null && <>，原始响应 {num(a.raw_bytes)} 字节</>}。
                      {a.summary_only
                        ? '本用例已达到保存上限，仅保留请求摘要。'
                        : '仅展示已保存的内容。'}
                      截断不影响判分。
                    </p>
                  )}
                  {(a.error || a.stream_error) && (
                    <ErrorNotice error={a.error || a.stream_error || ''} />
                  )}
                  <dl className="timings">
                    {[
                      ['首包', ms(a.ttfb_ms)],
                      ['首个 Token', ms(a.first_token_ms)],
                      ['首字', ms(a.first_text_ms)],
                      ['总耗时', ms(a.latency_ms)],
                    ].map(([k, v]) => (
                      <div key={k}>
                        <dt>{k}</dt>
                        <dd>{v}</dd>
                      </div>
                    ))}
                  </dl>
                  {!a.summary_only && (
                    <>
                      <div className="tabs">
                        {['请求', '响应原文', '解析结果', '响应头'].map((name, i) => (
                          <button key={name} aria-pressed={tab === i} onClick={() => setTab(i)}>
                            {name}
                          </button>
                        ))}
                      </div>
                      <JsonView
                        key={round + '-' + tab}
                        truncated={a.truncated}
                        value={
                          [
                            a.request,
                            a.raw_text || '未收到响应内容',
                            a.body ?? (a.truncated ? '未保留解析结果' : '无解析结果'),
                            a.headers,
                          ][tab]
                        }
                      />
                    </>
                  )}
                </>
              )}
            </>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

const finished = (r: Row) => r.requests !== undefined

function Cases({ id, rows, align }: { id: string; rows: Row[]; align: boolean }) {
  const [search, setSearch] = useState('')
  const [state, setState] = useState('')
  const [opened, open] = useState<Row>()
  if (align && !rows.some((r) => r.dimension === PARAM_SECTION))
    return <div className="empty">本次未选择参数对齐测试</div>
  const cases = rows.filter(
    (r) =>
      (!align || r.dimension === PARAM_SECTION) &&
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
          <span>
            {align ? '参数 / 用例' : '测试用例'} · {cases.length}
          </span>
          <span>{align ? '预期' : '状态'}</span>
          <span>{align ? '实测' : '耗时'}</span>
          <span>{align ? '判定说明' : 'Token（入 / 出）'}</span>
        </div>
        {!cases.length && <div className="empty">没有符合条件的用例</div>}
        {cases.map((row) => (
          <button className="case-row" key={row.key} disabled={!finished(row)} onClick={() => open(row)}>
            <span>
              <b>{align ? row.param || row.group : row.title}</b>
              <small>
                {row.id} · {align ? row.title : row.group}
              </small>
            </span>
            {align ? (
              <>
                <span>{row.expected || '—'}</span>
                <Status state={row.status} />
                <span className="note">{row.note || '—'}</span>
              </>
            ) : (
              <>
                <Status state={row.status} />
                <span>{ms(row.duration_ms)}</span>
                <span className="token-cell">
                  <span>Token 入 / 出　</span>
                  {num(row.input_tokens)} / {num(row.output_tokens)}
                </span>
              </>
            )}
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
    <section className="report">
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
            <button key={text} aria-pressed={i === tab} onClick={() => switchTab(i)}>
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
            openAnalysis={() => switchTab(3)}
          />
        ) : tab === 3 ? (
          <AnalysisPanel id={id} taskStatus={status} analysis={analysis} open={openCase} />
        ) : (
          <Cases key={model + '-' + tab} id={id} rows={rows} align={tab === 2} />
        )}
      </div>
      {cited && <Detail id={id} row={cited} close={() => openCited(undefined)} />}
      {status === 'completed' && analysis.data?.status === 'none' && (
        <Prompt
          id={id}
          generate={() => {
            switchTab(3)
            void analysis.generate()
          }}
        />
      )}
    </section>
  )
}
