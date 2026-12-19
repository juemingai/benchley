import { type ComponentProps, useEffect, useState } from 'react'
import {
  ChevronDown,
  ChevronRight,
  ClipboardList,
  AlertCircle,
  RefreshCw,
  LoaderCircle,
  Inbox,
} from 'lucide-react'
import { Button } from './components/ui/button'
import { api, fmtDate, protocols, type HistoryItem } from './api'
export { Button }

export const labels = {
  running: '运行中',
  completed: '已完成',
  waiting: '等待中',
  passed: '通过',
  failed: '未通过',
  skipped: '已跳过',
  na: '不适用',
  error: '异常',
  interrupted: '已中断',
  cancelled: '已停止',
}
export function Status({ state, task = false }: { state: keyof typeof labels; task?: boolean }) {
  return (
    <span className={'status ' + state}>
      {state === 'running' ? <Busy /> : <i />}
      {task && state === 'failed' ? '执行失败' : labels[state]}
    </span>
  )
}
export const Busy = () => <LoaderCircle aria-hidden size={15} className="animate-spin" />
export function ErrorNotice({ error, retry }: { error: string; retry?: () => void }) {
  return (
    <div className="notice" role="alert">
      <AlertCircle size={18} />
      <span className="flex-1">{error}</span>
      {retry && (
        <Button variant="outline" size="sm" onClick={retry}>
          <RefreshCw size={14} />
          重试
        </Button>
      )}
    </div>
  )
}
export function StatusFilter(props: ComponentProps<'select'>) {
  return (
    <div className="status-filter">
      <select {...props} />
      <ChevronDown size={16} aria-hidden />
    </div>
  )
}

export function History({ recent = false }: { recent?: boolean }) {
  const [tasks, setTasks] = useState<HistoryItem[]>()
  const [error, setError] = useState('')
  const [rev, reload] = useState(0)
  const [filter, setFilter] = useState('')
  const [search, setSearch] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    let timer: number
    async function load() {
      try {
        const data = await api<HistoryItem[]>('tasks', undefined, controller.signal)
        if (controller.signal.aborted) return
        setTasks(data)
        setError('')
        if (data.some((t) => t.status === 'running')) timer = window.setTimeout(load, 3000)
      } catch (e) {
        if (!controller.signal.aborted) setError((e as Error).message)
      }
    }
    load()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [rev])
  const list = recent
    ? tasks?.slice(0, 4)
    : tasks?.filter(
        (t) =>
          (!filter || t.status === filter) &&
          [t.config.provider, ...t.models].some((v) =>
            v.toLowerCase().includes(search.trim().toLowerCase()),
          ),
      )
  return (
    <section className={recent ? 'recent' : ''}>
      {recent ? (
        <div className="sectionhead">
          <h2>最近任务</h2>
          <a href="#history" className="subtle-link">
            查看全部 <ChevronRight size={15} />
          </a>
        </div>
      ) : (
        <>
          <div className="sectionhead">
            <h1>历史任务</h1>
            <Button asChild>
              <a href="#new">新建任务</a>
            </Button>
          </div>
          <div className="tools">
            <input
              type="search"
              aria-label="搜索任务"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜索提供商或模型…"
            />
            <StatusFilter
              aria-label="筛选状态"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            >
              <option value="">全部状态</option>
              <option value="running">运行中</option>
              <option value="completed">已完成</option>
              <option value="cancelled">已停止</option>
              <option value="failed">执行失败</option>
              <option value="interrupted">已中断</option>
            </StatusFilter>
          </div>
        </>
      )}
      {error ? (
        <ErrorNotice error={error} retry={() => reload(rev + 1)} />
      ) : (
        <div className="panel history">
          {!list ? (
            <div className="empty" role="status">
              正在读取任务…
            </div>
          ) : !list.length ? (
            <div className="empty">
              {tasks?.length ? (
                <>
                  <Inbox size={30} />
                  没有匹配的任务
                </>
              ) : (
                <>
                  <ClipboardList strokeWidth={1.4} size={32} />
                  <div>
                    <strong>暂无测试任务</strong>
                    <p>创建测试后，可在这里查看进度和报告。</p>
                  </div>
                </>
              )}
            </div>
          ) : (
            list.map((t) => (
              <a key={t.id} className="history-row" href={'#task/' + t.id}>
                <div className="min-w-0">
                  <strong className="truncate block">{t.config.provider}</strong>
                  <span className="truncate block">{t.models.join('、')}</span>
                </div>
                <span className="protocol">{protocols[t.config.protocol]}</span>
                <div>
                  <Status state={t.status} task />
                  {t.status === 'running' && (
                    <small className="block">
                      {t.done} / {t.total}
                    </small>
                  )}
                </div>
                <time>{fmtDate(t.created)}</time>
                <ChevronRight size={18} />
              </a>
            ))
          )}
        </div>
      )}
    </section>
  )
}
