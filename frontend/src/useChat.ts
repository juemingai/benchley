import { useCallback, useEffect, useRef, useState } from 'react'
import { useExternalStoreRuntime, type ThreadMessageLike } from '@assistant-ui/react'
import { api, type Chat, type ChatItem, type ChatSummary } from './api'
import { loadCredentials, redact, type Credentials } from './credentials'

type Part = Exclude<ThreadMessageLike['content'], string>[number]

function toPart(item: ChatItem): Part {
  switch (item.kind) {
    case 'tool':
      return {
        type: 'tool-call',
        toolCallId: 'tool-' + item.seq,
        toolName: item.name,
        args: item.args as never,
        // 执行状态以后端为准，界面从 artifact 读取完整记录。
        artifact: item,
        result: item.result ?? (['done', 'failed', 'denied'].includes(item.state) ? '' : undefined),
      }
    case 'thinking':
      return { type: 'reasoning', text: item.text }
    case 'error':
    case 'notice':
      return { type: `data-${item.kind}`, data: item.text }
    default:
      return { type: 'text', text: item.text }
  }
}

type Cached = { items: ChatItem[]; running: boolean; message: ThreadMessageLike }

/** 用户消息之间的全部输出合并为一条回复。内容没有变化的消息保持同一引用，避免重复渲染。 */
function toMessages(chat: Chat | undefined, cache: Map<string, Cached>): ThreadMessageLike[] {
  if (!chat) return []
  const groups: { id: string; items: ChatItem[] }[] = []
  for (const item of chat.items) {
    const last = groups.at(-1)
    if (item.kind === 'user') groups.push({ id: chat.id + '-u' + item.seq, items: [item] })
    else if (!last || last.items[0].kind === 'user')
      groups.push({ id: (last?.id ?? chat.id) + '-a', items: [item] })
    else last.items.push(item)
  }
  return groups.map(({ id, items }, i) => {
    const user = items[0].kind === 'user'
    const running = !user && chat.status === 'running' && i === groups.length - 1
    const old = cache.get(id)
    if (
      old &&
      old.running === running &&
      old.items.length === items.length &&
      old.items.every((item, n) => item === items[n])
    )
      return old.message
    const message: ThreadMessageLike = {
      id,
      role: user ? 'user' : 'assistant',
      content: items.map(toPart),
      ...(user ? {} : { status: running ? { type: 'running' } : { type: 'complete', reason: 'stop' } }),
    }
    cache.set(id, { items, running, message })
    return message
  })
}

function merge(prev: Chat | undefined, delta: Chat): Chat | undefined {
  if (!prev || prev.id !== delta.id || prev.version >= delta.version) return prev
  const items = new Map(prev.items.map((i) => [i.seq, i]))
  for (const item of delta.items) {
    if (item.deleted) items.delete(item.seq)
    else items.set(item.seq, item)
  }
  return { ...delta, items: [...items.values()].sort((a, b) => a.seq - b.seq) }
}

const newer = (prev: Chat | undefined, next: Chat) =>
  prev?.id === next.id && prev.version > next.version ? prev : next
const same = (message: ThreadMessageLike) => message

/** 任务的对话。会话在后端运行，关闭面板或页面不会中断。 */
export function useChat(task: string) {
  const [list, setList] = useState<ChatSummary[]>()
  const [chat, setChat] = useState<Chat>()
  const [error, setError] = useState('')
  const [connection, setConnection] = useState('')
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState(0)
  const [cache] = useState(() => new Map<string, Cached>())
  const wanted = useRef<string>(undefined)
  const started = useRef(false)

  const select = useCallback(async (id?: string) => {
    started.current = true
    wanted.current = id
    setError('')
    if (!id) return setChat(undefined)
    try {
      const next = await api<Chat>('chats/' + id)
      if (wanted.current === id) setChat((prev) => newer(prev, next))
    } catch (e) {
      setError((e as Error).message)
    }
  }, [])

  const { id, status } = chat ?? {}
  useEffect(() => {
    const abort = new AbortController()
    api<ChatSummary[]>('tasks/' + task + '/chats', undefined, abort.signal)
      .then((next) => {
        setList(next)
        // 首次打开时回到最近的会话，正在运行的优先。
        const recent = next.find((c) => c.status === 'running') ?? next[0]
        if (!started.current && recent) void select(recent.id)
      })
      .catch((e) => {
        if (!abort.signal.aborted) setError(e.message)
      })
    return () => abort.abort()
  }, [task, id, status, retry, select])

  useEffect(() => {
    if (!chat || status !== 'running') return
    const sse = new EventSource(`/api/chats/${chat.id}/events?since=${chat.version}`)
    sse.onmessage = (event) => {
      const delta: Chat = JSON.parse(event.data)
      setChat((prev) => merge(prev, delta))
      setConnection('')
      if (delta.status !== 'running') sse.close()
    }
    sse.onopen = () => setConnection('')
    sse.onerror = () => {
      // 后端返回 204 或错误状态时浏览器不再重连，改为重新读取会话。
      if (sse.readyState === EventSource.CLOSED) void select(chat.id)
      else setConnection('连接中断，正在重新连接…')
    }
    return () => {
      sse.close()
      setConnection('')
    }
  }, [id, status, retry])

  async function post(path: string, body: unknown) {
    setBusy(true)
    setError('')
    try {
      const next = await api<Chat>(path, body)
      started.current = true
      wanted.current = next.id
      setChat((prev) => newer(prev, next))
      return true
    } catch (e) {
      const message = (e as Error).message
      // 会话可能已在其他页面推进，读取最新状态后再显示原因。
      if (chat) await select(chat.id)
      setError(message)
      return false
    } finally {
      setBusy(false)
    }
  }

  /** text 为空时生成解读报告。 */
  const create = (text = '') =>
    post('tasks/' + task + '/chats', text ? { text: redact(text, loadCredentials(task)) } : {})

  function send(text: string) {
    if (!chat) return create(text)
    const saved = loadCredentials(task)
    return post(`chats/${chat.id}/messages`, {
      text: redact(text, saved),
      // 只有用户允许自动执行时才随消息附带凭据。
      ...(chat.auto && saved ? { credentials: saved } : {}),
    })
  }

  const decide = (calls: string[], approved: boolean, remember = false, credentials?: Credentials) =>
    post(`chats/${chat!.id}/decision`, {
      calls,
      approved,
      remember,
      ...(approved ? { credentials } : {}),
    })

  const running = status === 'running'
  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages: toMessages(chat, cache),
    convertMessage: same,
    isRunning: running || busy,
    onNew: async (message) => {
      const text = message.content.map((p) => (p.type === 'text' ? p.text : '')).join('')
      const composer = runtime.thread.composer
      // 发送失败时把文字放回输入框。
      if (!(await send(text)) && !composer.getState().text) composer.setText(text)
    },
    onCancel: async () => {
      if (chat && running) await post(`chats/${chat.id}/stop`, {})
    },
  })

  return {
    list,
    chat,
    error: error || connection,
    busy,
    runtime,
    select,
    create,
    send,
    decide,
    setAuto: (auto: boolean) => post(`chats/${chat!.id}/mode`, { auto }),
    reload: () => {
      setError('')
      setRetry(retry + 1)
      if (chat) void select(chat.id)
    },
  }
}
export type ChatState = ReturnType<typeof useChat>
