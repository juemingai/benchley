import { Info } from 'lucide-react'
import { Button } from './ui'
import { PARAM_SECTION, sectionName, type RunOptions, type Section } from './api'

type Props = {
  sections: Section[]
  value: RunOptions
  models: number
  onChange: (value: RunOptions) => void
  onReset: () => void
}

function SectionCard({
  section,
  checked,
  toggle,
}: {
  section: Section
  checked: boolean
  toggle: () => void
}) {
  const optional = section.name === PARAM_SECTION
  return (
    <label className={'option' + (optional ? ' wide' : '')}>
      <input type="checkbox" checked={checked} disabled={!section.applicable} onChange={toggle} />
      <span>
        <strong>
          {sectionName(section.name)}
          {optional && <small>可选</small>}
        </strong>
        <span className="option-text">{section.description}</span>
        {optional ? (
          <span className="option-text">结果在报告的「参数对齐」中查看。</span>
        ) : (
          <span className="option-checks">{section.checks.join('、')}</span>
        )}
        <small>
          {section.applicable
            ? `${optional ? '增加 ' : ''}${section.applicable} 条用例`
            : '当前上游格式不适用'}
          {section.applicable > 0 &&
            section.applicable < section.total &&
            `，另有 ${section.total - section.applicable} 条不适用`}
        </small>
      </span>
    </label>
  )
}

function Choices<T extends string>({
  title,
  name,
  value,
  items,
  onChange,
}: {
  title: string
  name: string
  value: T
  items: { value: T; label: string; text: string }[]
  onChange: (value: T) => void
}) {
  return (
    <fieldset className="choices">
      <legend>{title}</legend>
      <div className="options">
        {items.map((item) => (
          <label key={item.value} className="option">
            <input
              type="radio"
              name={name}
              checked={value === item.value}
              onChange={() => onChange(item.value)}
            />
            <span>
              <strong>{item.label}</strong>
              <span className="option-text">{item.text}</span>
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  )
}

export function TestOptions({ sections, value, models, onChange, onReset }: Props) {
  const chosen = sections.filter((s) => value.sections.includes(s.name))
  const count = chosen.reduce((sum, s) => sum + s.applicable, 0)
  // 按实际可运行的板块提示，协议不适用的检测不会发出请求。
  const has = (name: string) => chosen.some((s) => s.name === name)
  const native = (name: string) => chosen.some((s) => s.name === name && s.applicable === s.total)
  const notes = [
    has('稳定性并发') && '包含 10 路、20 路并发测试，可能触发限流。',
    has('缓存命中率') && '1 小时缓存验证需要等待约 6 分钟。',
    native('身份真实性') && '安全基线会发送 3 次违规请求，用于检查拒绝方式，可能被上游记录。',
    value.repeat === 10 && '重复 10 轮会明显增加请求次数、费用和耗时。',
  ].filter(Boolean)
  function toggle(name: string) {
    const next = value.sections.includes(name)
      ? value.sections.filter((s) => s !== name)
      : [...value.sections, name]
    onChange({ ...value, sections: next })
  }
  return (
    <>
      <fieldset className="choices">
        <legend>测试项目</legend>
        <div className="option-tools">
          <span aria-live="polite">
            已选 {chosen.length} / {sections.length} 项
          </span>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={() =>
              onChange({
                ...value,
                sections: sections.filter((s) => s.applicable).map((s) => s.name),
              })
            }
          >
            全选
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={onReset}>
            恢复默认
          </Button>
        </div>
        <div className="options">
          {sections.map((section) => (
            <SectionCard
              key={section.name}
              section={section}
              checked={value.sections.includes(section.name)}
              toggle={() => toggle(section.name)}
            />
          ))}
        </div>
      </fieldset>
      <Choices
        title="响应方式"
        name="stream"
        value={value.stream ? 'stream' : 'sync'}
        onChange={(mode) => onChange({ ...value, stream: mode === 'stream' })}
        items={[
          {
            value: 'sync',
            label: '同步',
            text: '等待完整结果后一次返回。流式专项和延迟测试仍使用流式。',
          },
          { value: 'stream', label: '流式', text: '通过 SSE 逐段返回，并检查事件和结束标志。' },
        ]}
      />
      <Choices
        title="重复轮数"
        name="repeat"
        value={value.repeat === 10 ? '10' : '1'}
        onChange={(n) => onChange({ ...value, repeat: n === '10' ? 10 : 1 })}
        items={[
          { value: '1', label: '1 轮', text: '费用低、速度快，适合日常检查。' },
          {
            value: '10',
            label: '10 轮',
            text: '至少 90% 的轮次通过才算通过，仅用于身份真实性、协议一致性和能力完整性。',
          },
        ]}
      />
      <div className="cost">
        <Info size={18} />
        <div>
          {count
            ? `每个模型运行 ${count} 条用例，共 ${models} 个模型。部分用例会多次请求。`
            : '请至少选择一个测试项目。'}
          {notes.map((note) => (
            <p key={String(note)}>{note}</p>
          ))}
          <p>请确认账户额度和限流，开始后将产生 API 费用。</p>
        </div>
      </div>
    </>
  )
}
