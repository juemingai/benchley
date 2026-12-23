import { useCallback, useEffect, useState } from 'react'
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
