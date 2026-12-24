import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Box, Settings2 } from 'lucide-react'
import { api, apiFormats, type ModelSettings, type ReaderChoice } from './api'
import { ErrorNotice } from './ui'

const CHANGED = 'benchley-reader-changed'

export function useModelSettings() {
  const [data, setData] = useState<ModelSettings>()
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    try {
      setData(await api<ModelSettings>('settings/models'))
      setError('')
    } catch (e) {
      setError((e as Error).message)
    }
  }, [])
  useEffect(() => {
    void load()
    // 对话面板和报告页可能同时显示所选模型，任何一处修改后都要更新。
    window.addEventListener(CHANGED, load)
    return () => window.removeEventListener(CHANGED, load)
  }, [load])
  return { data, error, load }
}

/** 可选的解读模型和当前选择，改动即保存。 */
function useReader(settings: ModelSettings) {
  const [error, setError] = useState('')
  const options = settings.providers
    .filter((p) => p.enabled)
    .flatMap((p) => p.models.map((m) => ({ provider: p, model: m })))
  const { reader } = settings
  const current = options.findIndex(
    (o) => o.provider.id === reader?.provider_id && o.model.id === reader.model_id,
  )
  const levels = options[current]?.model.reasoning_levels ?? []
  async function save(choice: ReaderChoice) {
    try {
      await api('settings/reader', choice)
      setError('')
      window.dispatchEvent(new Event(CHANGED))
    } catch (e) {
      setError((e as Error).message)
    }
  }
  const pick = ({ provider, model }: (typeof options)[number]) =>
    save({ provider_id: provider.id, model_id: model.id, reasoning: null })
  const setReasoning = (value: string) => reader && save({ ...reader, reasoning: value || null })
  return { options, current, levels, reasoning: reader?.reasoning ?? '', pick, setReasoning, error }
}

/** 报告解读模型与推理等级的选择。 */
export default function ReaderSelect({ settings }: { settings: ModelSettings }) {
  const { options, current, levels, reasoning, pick, setReasoning, error } = useReader(settings)
  return (
    <>
      <div className="fields">
        <label>
          报告解读模型
          <select value={current} onChange={(e) => void pick(options[+e.target.value])}>
            {options.map((o, i) => (
              <option key={o.provider.id + '/' + o.model.id} value={i}>
                {o.provider.name} · {o.model.id}
              </option>
            ))}
          </select>
        </label>
        {levels.length > 0 && (
          <label>
            推理等级
            <select value={reasoning} onChange={(e) => void setReasoning(e.target.value)}>
              <option value="">默认</option>
              {levels.map((level) => (
                <option key={level}>{level}</option>
              ))}
            </select>
          </label>
        )}
      </div>
      {error && <ErrorNotice error={error} />}
    </>
  )
}

export const MENU = 'reader-menu'

/** 输入框底栏的模型按钮，点击后打开 ReaderMenu。 */
export function ReaderButton({ settings }: { settings?: ModelSettings }) {
  const model = settings?.reader?.model_id
  return (
    <button
      type="button"
      className="reader-button"
      popoverTarget={MENU}
      aria-label={'模型：' + (model ?? '未选择')}
    >
      <Box size={15} aria-hidden />
      <span>{model ?? '模型'}</span>
    </button>
  )
}

/** 在输入框上方弹出的模型列表，推理等级显示在选中的模型下方。 */
export function ReaderMenu({ settings, error }: { settings?: ModelSettings; error: string }) {
  return (
    <div
      id={MENU}
      className="reader-menu"
      popover="auto"
      role="group"
      aria-label="模型配置"
      onToggle={(e) => {
        const checked = e.currentTarget.querySelector('.reader-row:has(input:checked)')
        if (e.newState === 'open') checked?.scrollIntoView({ block: 'nearest' })
      }}
    >
      <div className="reader-menu-head">
        <span>模型配置</span>
        <a href="#settings">
          <Settings2 size={14} aria-hidden />
          管理模型
        </a>
      </div>
      {error && <ErrorNotice error={error} />}
      {settings && <ReaderList settings={settings} />}
      <p className="caption">
        切换后从下一条消息开始使用。对话和脱敏后的测试记录会发送给该模型，并产生费用。
      </p>
    </div>
  )
}

function ReaderList({ settings }: { settings: ModelSettings }) {
  const { options, current, levels, reasoning, pick, setReasoning, error } = useReader(settings)
  return (
    <div className="reader-list">
      {error && <ErrorNotice error={error} />}
      {!options.length && <p className="empty">还没有可用的模型，请先在设置中接入。</p>}
      {options.map((option, i) => (
        <div key={option.provider.id + '/' + option.model.id} className="reader-row">
          <label>
            <input
              type="radio"
              name="reader-model"
              checked={i === current}
              onChange={() => void pick(option)}
            />
            <span>
              <strong>
                {option.provider.name} · {option.model.id}
              </strong>
              <small>{apiFormats[option.provider.format]}</small>
            </span>
          </label>
          {i === current && levels.length > 0 && (
            <fieldset>
              <legend>推理等级</legend>
              {['', ...levels].map((level) => (
                <label key={level}>
                  <input
                    type="radio"
                    name="reader-reasoning"
                    checked={reasoning === level}
                    onChange={() => void setReasoning(level)}
                  />
                  <span>{level || '默认'}</span>
                </label>
              ))}
            </fieldset>
          )}
        </div>
      ))}
    </div>
  )
}

/** 选择解读模型后才显示后续操作，尚未接入模型时引导到设置。 */
export function ReaderGate({ children }: { children: ReactNode }) {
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
      <ReaderSelect settings={data} />
      {children}
    </>
  )
}
