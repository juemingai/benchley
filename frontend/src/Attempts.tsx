import { useState } from 'react'
import { ms, num, type Attempt } from './api'
import { Button, ErrorNotice } from './ui'

export function JsonView({ value, truncated }: { value: unknown; truncated?: boolean }) {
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

/** 逐次查看请求、响应原文和耗时。 */
export function Attempts({ attempts }: { attempts: Attempt[] }) {
  const [round, changeRound] = useState(0)
  const [tab, setTab] = useState(0)
  const a = attempts[round]
  if (!a) return null
  return (
    <>
      <div className="sectionhead mt-6">
        <h3>请求记录</h3>
        <span>{attempts.length} 次请求</span>
      </div>
      <select
        className="w-full mt-3"
        aria-label="选择请求"
        value={round}
        onChange={(e) => changeRound(+e.target.value)}
      >
        {attempts.map((entry, i) => (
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
          {a.summary_only ? '本用例已达到保存上限，仅保留请求摘要。' : '仅展示已保存的内容。'}
          截断不影响判分。
        </p>
      )}
      {(a.error || a.stream_error) && <ErrorNotice error={a.error || a.stream_error || ''} />}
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
  )
}
