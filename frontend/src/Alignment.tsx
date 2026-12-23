import { useDeferredValue, useMemo, useState } from 'react'
import { Copy, Info } from 'lucide-react'
import { PARAM_SECTION, type Aligned, type AlignedRow, type Baseline, type Snapshot } from './api'
import { Button, ErrorNotice, StatusFilter, labels } from './ui'
import { useReport } from './useReport'

const REFRESH_MS = 5000
const columns = [
  '用例编号',
  '提供商',
  '参数名称',
  '测试值',
  '用例类型',
  'HTTP 返回值',
  '对齐结论',
  '响应原文',
]
const roles = { base: '主基线', ref: '参考基线' }

function CopyButton({ text }: { text: string }) {
  const [state, setState] = useState('复制')
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setState('已复制')
    } catch {
      // 非安全上下文没有剪贴板权限，可手动选中文字复制。
      setState('复制失败')
    }
    window.setTimeout(() => setState('复制'), 1600)
  }
  return (
    <Button size="sm" variant="outline" onClick={copy} aria-live="polite">
      <Copy size={12} aria-hidden />
      {state}
    </Button>
  )
}

function Line({
  row,
  group,
  open,
}: {
  row: AlignedRow
  group: Aligned['groups'][number]
  open: () => void
}) {
  return (
    <tr className={row.role === 'ref' ? 'ref-row' : row.role}>
      <th scope="row">
        {row.role === 'platform' ? (
          <button className="ref" onClick={open} title="查看用例详情">
            {group.id}
          </button>
        ) : (
          roles[row.role]
        )}
      </th>
      <td>{row.provider}</td>
      <td>
        <code>{group.param}</code>
      </td>
      <td>
        {row.title}
        {row.value && <code className="value">{row.value}</code>}
      </td>
      <td>{row.kind}</td>
      <td className="http">{row.http ?? '—'}</td>
      <td className={'aligned ' + row.tone}>
        <strong>{row.conclusion}</strong>
        {row.note && <p>{row.note}</p>}
        {row.role === 'platform' && (
          <p className="judgement">
            判定{labels[group.status]}：{group.judgement || '—'}
          </p>
        )}
      </td>
      <td>
        <div className="raw">{row.raw}</div>
        <CopyButton text={row.raw} />
      </td>
    </tr>
  )
}

const source = (b: Baseline) => `${b.label}（${b.model}，${b.tested_at} 实测）`

function Table({ data, open }: { data: Aligned; open: (seq: number) => void }) {
  const [code, setCode] = useState('')
  const [kind, setKind] = useState('')
  const [param, setParam] = useState('')
  const [query, setQuery] = useState('')
  const search = useDeferredValue(query.trim().toLowerCase())
  const { groups } = data
  const texts = useMemo(
    () =>
      groups.map((g) =>
        [g.id, g.param, g.judgement, ...g.rows.flatMap((r) => [r.title, r.value, r.note, r.raw])]
          .join('\n')
          .toLowerCase(),
      ),
    [groups],
  )
  const options = (pick: (g: Aligned['groups'][number]) => string) =>
    [...new Set(groups.map(pick))].sort().map((v) => <option key={v}>{v}</option>)
  const shown = groups.filter(
    (g, i) =>
      (!code || g.code === code) &&
      (!kind || g.kind === kind) &&
      (!param || g.top === param) &&
      texts[i].includes(search),
  )
  return (
    <>
      <div className="align-filters" role="search" aria-label="筛选参数对齐结果">
        <StatusFilter aria-label="对齐结论" value={code} onChange={(e) => setCode(e.target.value)}>
          <option value="">全部结论</option>
          {data.counts
            .filter((c) => c.count)
            .map((c) => (
              <option key={c.code} value={c.code}>
                {c.label}
              </option>
            ))}
        </StatusFilter>
        <StatusFilter aria-label="用例类型" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">全部类型</option>
          {options((g) => g.kind)}
        </StatusFilter>
        <StatusFilter aria-label="参数" value={param} onChange={(e) => setParam(e.target.value)}>
          <option value="">全部参数</option>
          {options((g) => g.top)}
        </StatusFilter>
        <input
          type="search"
          aria-label="搜索参数对齐"
          placeholder="搜索参数、测试项或响应原文…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <span aria-live="polite">
          显示 {shown.length} / {groups.length} 个用例
        </span>
      </div>
      {shown.length ? (
        <div className="align-wrap" role="region" aria-label="参数对齐明细" tabIndex={0}>
          <table className="align">
            <thead>
              <tr>
                {columns.map((name) => (
                  <th key={name} scope="col">
                    {name}
                  </th>
                ))}
              </tr>
            </thead>
            {shown.map((group) => (
              <tbody key={group.seq}>
                {group.rows.map((row) => (
                  <Line
                    key={row.role + row.provider}
                    row={row}
                    group={group}
                    open={() => open(group.seq)}
                  />
                ))}
              </tbody>
            ))}
          </table>
        </div>
      ) : (
        <div className="empty">没有符合条件的用例</div>
      )}
    </>
  )
}

export default function Alignment({
  task,
  model,
  openCase,
}: {
  task: Snapshot
  model: number
  openCase: (model: number, seq: number) => void
}) {
  if (!task.cases.some((r) => r.model === model && r.dimension === PARAM_SECTION))
    return <div className="empty">本次未选择参数对齐测试</div>
  return <Content task={task} model={model} openCase={openCase} />
}

function Content({ task, model, openCase }: Parameters<typeof Alignment>[0]) {
  const { data, error, reload } = useReport<Aligned>('alignment', task, model, REFRESH_MS)
  if (!data)
    return error ? (
      <ErrorNotice error={error} retry={reload} />
    ) : (
      <div className="empty" role="status">
        正在对比基线…
      </div>
    )
  return (
    <div className="alignment">
      {error && <ErrorNotice error={error} retry={reload} />}
      <div className="cost">
        <Info size={18} aria-hidden />
        <div>
          {data.baseline ? `主基线：${source(data.baseline)}` : '没有可用的主基线'}
          {data.references.length > 0 && `。参考基线：${data.references.map(source).join('、')}`}
          {data.notices.map((text) => (
            <p key={text}>{text}</p>
          ))}
          <p>对齐结论只按主基线判定。缓存命中率、并发、渠道采样等多轮专项不参与，见「测试汇总」。</p>
        </div>
      </div>
      <ul className="align-stats" aria-label="对齐结论统计">
        {data.counts.map((c) => (
          <li key={c.code} className={c.tone}>
            <b>{c.count}</b>
            <strong>{c.label}</strong>
            <span>{c.description}</span>
          </li>
        ))}
      </ul>
      {data.groups.length ? (
        <Table data={data} open={(seq) => openCase(model, seq)} />
      ) : (
        <div className="empty" role="status">
          {task.status === 'running' ? '尚无已完成的用例，完成后自动显示' : '没有可对比的用例'}
        </div>
      )}
    </div>
  )
}
