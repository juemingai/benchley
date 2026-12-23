import { useEffect, useRef, useState } from 'react'
import { api, type Snapshot } from './api'

/** 读取单个模型的报告数据。运行中随完成进度刷新，两次请求保持最小间隔，刷新时保留上一次的内容。 */
export function useReport<T>(
  kind: 'scorecard' | 'alignment',
  task: Snapshot,
  model: number,
  interval: number,
) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const last = useRef(0)
  const { id, status } = task
  const done = task.cases.filter((r) => r.model === model && r.requests !== undefined).length
  useEffect(() => {
    const abort = new AbortController()
    const timer = window.setTimeout(
      () => {
        last.current = Date.now()
        api<T>(`tasks/${id}/${kind}/${model}`, undefined, abort.signal)
          .then((next) => {
            setData(next)
            setError('')
          })
          .catch((e) => {
            if (!abort.signal.aborted) setError(e.message)
          })
      },
      Math.max(0, last.current + interval - Date.now()),
    )
    return () => {
      clearTimeout(timer)
      abort.abort()
    }
  }, [kind, id, model, status, done, retry, interval])
  return { data, error, reload: () => setRetry(retry + 1) }
}
