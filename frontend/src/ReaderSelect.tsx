import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { api, type ModelSettings, type ReaderChoice } from './api'
import { ErrorNotice } from './ui'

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
  }, [load])
  return { data, error, load }
}

/** 报告解读模型与推理等级的选择，改动即保存。 */
export default function ReaderSelect({
  settings,
  onSaved,
}: {
  settings: ModelSettings
  onSaved: () => Promise<void>
}) {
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
      await onSaved()
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return (
    <>
      <div className="fields">
        <label>
          报告解读模型
          <select
            value={current}
            onChange={(e) => {
              const picked = options[+e.target.value]
              void save({
                provider_id: picked.provider.id,
                model_id: picked.model.id,
                reasoning: null,
              })
            }}
          >
            {options.map((o, i) => (
              <option key={o.provider.id + '/' + o.model.id} value={i}>
                {o.provider.name} · {o.model.id}
              </option>
            ))}
          </select>
        </label>
        {levels.length > 0 && reader && (
          <label>
            推理等级
            <select
              value={reader.reasoning ?? ''}
              onChange={(e) => void save({ ...reader, reasoning: e.target.value || null })}
            >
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
      <ReaderSelect settings={data} onSaved={load} />
      {children}
    </>
  )
}
