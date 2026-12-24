import { memo, useEffect, useState, type KeyboardEvent } from 'react'
import { createPortal } from 'react-dom'
import {
  AssistantRuntimeProvider,
  AuiIf,
  ComposerPrimitive,
  MessagePartPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
} from '@assistant-ui/react'
import { MarkdownTextPrimitive } from '@assistant-ui/react-markdown'
import remarkGfm from 'remark-gfm'
import {
  ArrowDown,
  ArrowUp,
  MessageCircle,
  Plus,
  Rocket,
  Sparkles,
  Square,
  Workflow,
  X,
} from 'lucide-react'
import { fmtDate, type ChatStatus, type Task, type ToolItem } from './api'
import { Approval, ProbeDetail, ToolLine } from './ChatTools'
import { ReaderButton, ReaderMenu, useModelSettings } from './ReaderSelect'
import { Busy, Button, ErrorNotice } from './ui'
import type { ChatState } from './useChat'

const NARROW = '(max-width: 680px)'

/** 任务页右下角的对话入口。 */
export function ChatButton({ status, open }: { status?: ChatStatus; open: () => void }) {
  return (
    <button className="chat-button" onClick={open}>
      {status === 'running' ? <Busy /> : <MessageCircle size={18} aria-hidden />}与 AI 对话
      {status === 'waiting' && <small>待确认</small>}
    </button>
  )
}

const markdown = {
  // 内容可能引用被测平台的响应：不加载图片，避免借图片地址外传数据。
  img: ({ alt, src }: { alt?: string; src?: string | Blob }) => (
    <span>
      [图片{alt ? '：' + alt : ''}
      {typeof src === 'string' && ' ' + src}]
    </span>
  ),
  a: ({ href, children }: React.ComponentProps<'a'>) => (
    <a href={href} target="_blank" rel="noopener noreferrer" title={href}>
      {children}
    </a>
  ),
  table: ({ children }: React.ComponentProps<'table'>) => (
    <div className="md-table" tabIndex={0}>
      <table>{children}</table>
    </div>
  ),
}
const plugins = [remarkGfm]
const Markdown = memo(() => (
  <MarkdownTextPrimitive className="md" remarkPlugins={plugins} components={markdown} skipHtml />
))

function UserMessage() {
  return (
    <MessagePrimitive.Root className="msg-user">
      <MessagePrimitive.Parts>
        {() => <MessagePartPrimitive.Text component="p" />}
      </MessagePrimitive.Parts>
    </MessagePrimitive.Root>
  )
}

function AssistantMessage(actions: { openProbe: (n: number) => void; openReport: () => void }) {
  return (
    <MessagePrimitive.Root className="msg-ai">
      <MessagePrimitive.Parts>
        {({ part }) => {
          switch (part.type) {
            case 'text':
              return part.text ? <Markdown /> : <></>
            case 'reasoning':
              return (
                <details className="thinking">
                  <summary>思考过程</summary>
                  <p>{part.text}</p>
                </details>
              )
            case 'tool-call':
              return <ToolLine item={part.artifact as ToolItem} {...actions} />
            case 'data':
              return part.name === 'error' ? (
                <ErrorNotice error={String(part.data)} />
              ) : (
                <p className="caption">{String(part.data)}</p>
              )
            default:
              return <></>
          }
        }}
      </MessagePrimitive.Parts>
    </MessagePrimitive.Root>
  )
}

const examples = [
  { icon: Rocket, text: '哪些问题会影响接入生产环境？' },
  { icon: Workflow, text: '流式响应和工具调用有没有异常？' },
]

function Welcome({
  state,
  connected,
  generate,
}: {
  state: ChatState
  connected: boolean
  generate: () => void
}) {
  return (
    <div className="chat-welcome">
      <h3>想了解这次测试的什么？</h3>
      <p className="caption">AI 可以查看全部测试记录、对照官方基线，并在你同意后向被测平台复测。</p>
      {connected ? (
        <>
          <button disabled={state.busy} onClick={generate}>
            <Sparkles size={17} aria-hidden />
            生成解读报告
          </button>
          {examples.map(({ icon: Icon, text }) => (
            <button key={text} disabled={state.busy} onClick={() => void state.create(text)}>
              <Icon size={17} aria-hidden />
              {text}
            </button>
          ))}
        </>
      ) : (
        <p>
          还没有可用的模型，请先到{' '}
          <a className="link" href="#settings">
            设置
          </a>{' '}
          中接入。
        </p>
      )}
    </div>
  )
}

/** 停靠在右侧的对话面板，窄屏时占满屏幕。 */
export default function ChatPanel({
  state,
  config,
  close,
  generate,
  openReport,
}: {
  state: ChatState
  config: Task['config']
  close: () => void
  generate: () => void
  openReport: () => void
}) {
  const { chat, list, error, busy, runtime } = state
  const models = useModelSettings()
  const [probe, openProbe] = useState<number>()
  const waiting = chat?.status === 'waiting'
  const running = busy || chat?.status === 'running'
  // 触屏设备不自动聚焦，避免打开面板就弹出键盘。
  const [autoFocus] = useState(() => matchMedia('(pointer: fine)').matches)

  useEffect(() => {
    // 窄屏时面板盖住整个页面，焦点不应落到后面的内容上。
    const page = document.getElementById('root')!
    const media = matchMedia(NARROW)
    const update = () => {
      page.inert = media.matches
    }
    update()
    media.addEventListener('change', update)
    return () => {
      media.removeEventListener('change', update)
      page.inert = false
      requestAnimationFrame(() => document.querySelector<HTMLElement>('.chat-button')?.focus())
    }
  }, [])

  function onKeyDown(e: KeyboardEvent) {
    // 运行中在输入框按 Esc 用于停止，由输入框处理并阻止默认行为。
    if (e.key !== 'Escape' || e.defaultPrevented || e.nativeEvent.isComposing) return
    // 模型列表打开时，浏览器会用这次 Esc 关闭列表。
    if (!e.currentTarget.querySelector(':popover-open')) close()
  }
  const showReport = () => {
    openReport()
    if (matchMedia(NARROW).matches) close()
  }
  // 挂到 body：main 是容器查询的容器，会改变固定定位的参照。
  return createPortal(
    <>
      <aside className="chat" aria-label="与 AI 对话" onKeyDown={onKeyDown}>
        <AssistantRuntimeProvider runtime={runtime}>
          <header>
            <select
              aria-label="切换会话"
              value={chat?.id ?? ''}
              onChange={(e) => void state.select(e.target.value || undefined)}
            >
              <option value="">新对话</option>
              {chat && !list?.some((c) => c.id === chat.id) && (
                <option value={chat.id}>{chat.title}</option>
              )}
              {list?.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.title} · {fmtDate(c.created)}
                </option>
              ))}
            </select>
            <Button
              size="icon"
              variant="ghost"
              aria-label="新建对话"
              onClick={() => void state.select()}
            >
              <Plus size={19} />
            </Button>
            <Button size="icon" variant="ghost" aria-label="关闭对话" onClick={close}>
              <X size={19} />
            </Button>
          </header>
          <ThreadPrimitive.Root className="thread">
            <ThreadPrimitive.Viewport className="thread-view">
              {!chat && (
                <Welcome
                  state={state}
                  connected={!models.data || !!models.data.reader}
                  generate={generate}
                />
              )}
              <ThreadPrimitive.Messages>
                {({ message }) =>
                  message.role === 'user' ? (
                    <UserMessage />
                  ) : (
                    <AssistantMessage openProbe={openProbe} openReport={showReport} />
                  )
                }
              </ThreadPrimitive.Messages>
              {running && (
                <p className="thread-busy" role="status">
                  <Busy /> 正在处理…
                </p>
              )}
              {waiting && (
                <Approval
                  key={chat.items.filter((i) => i.kind === 'tool' && i.state === 'waiting').at(-1)?.seq}
                  chat={chat}
                  config={config}
                  state={state}
                />
              )}
              {error && <ErrorNotice error={error} retry={state.reload} />}
            </ThreadPrimitive.Viewport>
            <div className="composer-area">
              <ThreadPrimitive.ScrollToBottom className="to-bottom" aria-label="回到底部">
                <ArrowDown size={16} />
              </ThreadPrimitive.ScrollToBottom>
              <ComposerPrimitive.Root className="composer">
                <ComposerPrimitive.Input
                  aria-label="消息"
                  placeholder={waiting ? '直接发消息会拒绝上面的操作…' : '继续提问，或让 AI 复测…'}
                  maxLength={20000}
                  maxRows={8}
                  autoFocus={autoFocus}
                />
                <div className="composer-bar">
                  <ReaderButton settings={models.data} />
                  {chat && (
                    <select
                      aria-label="复测授权"
                      title="自动复测每轮最多 10 次，超出后再次确认"
                      value={chat.auto ? 'auto' : 'ask'}
                      disabled={running}
                      onChange={(e) => void state.setAuto(e.target.value === 'auto')}
                    >
                      <option value="ask">复测前先确认</option>
                      <option value="auto">自动复测</option>
                    </select>
                  )}
                  <AuiIf condition={(s) => !s.thread.isRunning}>
                    <ComposerPrimitive.Send className="send primary" aria-label="发送">
                      <ArrowUp size={18} />
                    </ComposerPrimitive.Send>
                  </AuiIf>
                  <AuiIf condition={(s) => s.thread.isRunning}>
                    <ComposerPrimitive.Cancel className="send primary" aria-label="停止">
                      <Square size={14} fill="currentColor" />
                    </ComposerPrimitive.Cancel>
                  </AuiIf>
                </div>
              </ComposerPrimitive.Root>
              {/* 放在输入框的表单外，选择模型不会影响发送。 */}
              <ReaderMenu settings={models.data} error={models.error} />
              <p className="caption">AI 可能出错，请结合原始记录复核</p>
            </div>
          </ThreadPrimitive.Root>
        </AssistantRuntimeProvider>
      </aside>
      {chat && probe != null && (
        <ProbeDetail chat={chat.id} number={probe} close={() => openProbe(undefined)} />
      )}
    </>,
    document.body,
  )
}
