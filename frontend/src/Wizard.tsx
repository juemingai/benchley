import { useEffect, useState } from 'react'
import {
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronDown,
  Eye,
  EyeOff,
  ListFilter,
  LoaderCircle,
  Play,
  Plug,
  Plus,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import claude from '@lobehub/icons-static-svg/icons/claude-color.svg'
import gpt from '@lobehub/icons-static-svg/icons/openai.svg'
import gemini from '@lobehub/icons-static-svg/icons/gemini-color.svg'
import { Button, ErrorNotice, History } from './ui'
import { TestOptions } from './TestOptions'
import { saveCredentials } from './credentials'
import {
  api,
  protocols,
  authTypes,
  type Channel,
  type Config,
  type RunOptions,
  type Section,
} from './api'

const families = [
  { title: 'Claude', by: 'Anthropic', icon: claude },
  { title: 'ChatGPT', by: 'OpenAI', icon: gpt },
  { title: 'Gemini', by: 'Google', icon: gemini },
]
const steps = ['模型系列', '配置提供商', '选择模型', '选择测试项目']
const initial: Config & { api_key: string } = {
  provider: '',
  website: '',
  base_url: '',
  api_key: '',
  protocol: 'anthropic',
  auth: 'bearer',
  effort: 'auto',
}
type Listing = { models: string[]; sections: Section[]; channels: Channel[] }
const defaults = (sections: Section[]): RunOptions => ({
  sections: sections.filter((s) => s.default && s.applicable).map((s) => s.name),
  stream: false,
  repeat: 1,
})
function Stepper({ step }: { step: number }) {
  return (
    <ol className="stepper" aria-label="创建步骤">
      {steps.map((name, i) => (
        <li
          key={name}
          className={i <= step ? 'active' : ''}
          aria-current={i === step ? 'step' : undefined}
        >
          <b>{i < step ? <Check size={14} strokeWidth={2.5} /> : i + 1}</b>
          <span>{name}</span>
        </li>
      ))}
    </ol>
  )
}

export default function Wizard() {
  const [step, setStep] = useState(0)
  const [config, setConfig] = useState(initial)
  const [headers, setHeaders] = useState<{ name: string; value: string }[]>([])
  const [showKey, setShowKey] = useState(false)
  const [token, setToken] = useState('')
  const [error, setError] = useState('')
  const [listing, setListing] = useState<Listing>()
  const [selected, setSelected] = useState<string[]>([])
  const [options, setOptions] = useState<RunOptions>()
  const [query, setQuery] = useState('')
  const [busy, setBusy] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  function goto(index: number) {
    setStep(index)
    setError('')
    window.scrollTo(0, 0)
    requestAnimationFrame(() =>
      document.querySelector<HTMLElement>('#step-title')?.focus({ preventScroll: true }),
    )
  }
  const dirty = !!(config.api_key || headers.length)
  useEffect(() => {
    if (!dirty) return
    function warn(event: BeforeUnloadEvent) {
      event.preventDefault()
      event.returnValue = true
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])
  function invalidate() {
    setToken('')
    setSelected([])
    setListing(undefined)
    setOptions(undefined)
    setError('')
    setQuery('')
  }
  function field(key: keyof typeof config) {
    return {
      name: key,
      value: config[key],
      onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
        setConfig({ ...config, [key]: e.target.value })
        invalidate()
      },
    }
  }
  function changeHeaders(next: typeof headers) {
    setHeaders(next)
    invalidate()
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy) return
    if (step === 2) {
      goto(3)
      return
    }
    const names = headers.map((h) => h.name.trim().toLowerCase())
    if (new Set(names).size !== names.length) {
      setError('自定义请求头名称不能重复')
      return
    }
    const settings = {
      ...config,
      headers: Object.fromEntries(headers.map((h) => [h.name.trim(), h.value.trim()])),
    }
    setBusy(true)
    setError('')
    try {
      if (step === 1 && !token) {
        const result = await api<{ token: string }>('connect', settings)
        setToken(result.token)
      } else if (step === 1) {
        const result = await api<Listing>('models', { config: settings, token })
        if (!result.models.length) {
          setError('连接正常，但上游没有可用模型。请检查账户权限后重试。')
          return
        }
        setListing(result)
        setOptions(options ?? defaults(result.sections))
        setSelected(selected.filter((m) => result.models.includes(m)))
        goto(2)
      } else {
        const task = await api<{ id: string }>('tasks', {
          config: settings,
          token,
          models: selected,
          ...options,
        })
        saveCredentials(task.id, { api_key: settings.api_key.trim(), headers: settings.headers })
        setConfig(initial)
        setHeaders([])
        location.hash = 'task/' + task.id
      }
    } catch (ex) {
      const message = (ex as Error).message
      if (message.includes('连接已失效')) {
        invalidate()
        goto(1)
      }
      setError(message)
    } finally {
      setBusy(false)
    }
  }
  const filtered =
    listing?.models.filter((m) => m.toLowerCase().includes(query.trim().toLowerCase())) ?? []
  return (
    <>
      <div className="sectionhead wizard-head">
        <h1>新建任务</h1>
        <Stepper step={step} />
      </div>
      {step === 0 ? (
        <>
          <section className="panel stage">
            <h2 id="step-title" tabIndex={-1}>
              选择模型系列
            </h2>
            <p className="caption">选择要评测的模型系列，下一步配置服务提供商。</p>
            <div className="families" role="group" aria-label="模型系列">
              {families.map(({ title, by, icon }, i) => (
                <button key={title} className="family" disabled={i !== 0} onClick={() => goto(1)}>
                  <img width="40" height="40" src={icon} alt="" />
                  {i === 0 ? (
                    <span className="picked">
                      <Check size={13} strokeWidth={3} />
                    </span>
                  ) : (
                    <small>即将支持</small>
                  )}
                  <strong>{title}</strong>
                  <span>{by}</span>
                </button>
              ))}
            </div>
            <div className="next-row">
              <div className="stream-label">
                <i />
                支持同步与流式
              </div>
              <Button onClick={() => goto(1)}>
                下一步
                <ArrowRight size={17} />
              </Button>
            </div>
          </section>
          <History recent />
        </>
      ) : (
        <form className="panel stage" onSubmit={submit} autoComplete="off">
          <div className="sectionhead">
            <h2 id="step-title" tabIndex={-1}>
              {['', '配置提供商', '选择测试模型', '选择测试项目'][step]}
            </h2>
            <span className="family-name">
              <img width="20" height="20" src={claude} alt="" />
              Claude
            </span>
          </div>
          <fieldset disabled={busy}>
            {step === 1 ? (
              <>
                <div className="fields">
                  <label>
                    提供商名称 <em>*</em>
                    <input
                      {...field('provider')}
                      maxLength={100}
                      placeholder="例如 Anthropic"
                      required
                    />
                  </label>
                  <label>
                    官网链接 <small>选填</small>
                    <input
                      {...field('website')}
                      type="url"
                      spellCheck={false}
                      placeholder="https://www.anthropic.com"
                    />
                  </label>
                  <label className="wide">
                    请求地址 <em>*</em>
                    <input
                      {...field('base_url')}
                      spellCheck={false}
                      type="url"
                      placeholder="https://api.anthropic.com"
                      required
                    />
                  </label>
                  <div>
                    <label htmlFor="key">
                      API Key <em>*</em>
                    </label>
                    <div className="key-input">
                      <input
                        id="key"
                        {...field('api_key')}
                        type={showKey ? 'text' : 'password'}
                        autoComplete="new-password"
                        spellCheck={false}
                        placeholder="输入 API Key…"
                        required
                      />
                      <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        onClick={() => setShowKey(!showKey)}
                        aria-label={showKey ? '隐藏密钥' : '显示密钥'}
                      >
                        {showKey ? <EyeOff size={17} /> : <Eye size={17} />}
                      </Button>
                    </div>
                    <p className="caption">
                      任务创建后，API Key 和自定义请求头会保存在本浏览器，供 AI
                      复测时使用。可在设置中清除。
                    </p>
                  </div>
                  <label>
                    推理等级
                    <select {...field('effort')}>
                      <option value="auto">自动（跟随用例）</option>
                      {['low', 'medium', 'high', 'xhigh', 'max'].map((k) => (
                        <option key={k}>{k}</option>
                      ))}
                    </select>
                  </label>
                  <div className="wide">
                    <div className="flex items-center justify-between">
                      <span className="field-label">
                        自定义 Headers <small>选填</small>
                      </span>
                      <Button
                        variant="outline"
                        size="sm"
                        type="button"
                        disabled={headers.length >= 30}
                        onClick={() => changeHeaders([...headers, { name: '', value: '' }])}
                      >
                        <Plus size={15} />
                        添加请求头
                      </Button>
                    </div>
                    {headers.map((h, i) => (
                      <div className="header-inputs" key={i}>
                        <input
                          required
                          name={'header-name-' + i}
                          aria-label={'请求头名称 ' + (i + 1)}
                          value={h.name}
                          spellCheck={false}
                          placeholder="名称"
                          onChange={(e) =>
                            changeHeaders(
                              headers.map((v, n) => (n === i ? { ...v, name: e.target.value } : v)),
                            )
                          }
                        />
                        <input
                          required
                          type="password"
                          autoComplete="new-password"
                          name={'header-value-' + i}
                          aria-label={'请求头值 ' + (i + 1)}
                          value={h.value}
                          placeholder="值"
                          onChange={(e) =>
                            changeHeaders(
                              headers.map((v, n) => (n === i ? { ...v, value: e.target.value } : v)),
                            )
                          }
                        />
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          aria-label={'移除请求头 ' + (i + 1)}
                          onClick={() => changeHeaders(headers.filter((_, n) => n !== i))}
                        >
                          <X size={16} />
                        </Button>
                      </div>
                    ))}
                  </div>
                </div>
                <div className="advanced">
                  <button type="button" aria-expanded={advanced} onClick={() => setAdvanced(!advanced)}>
                    <SlidersHorizontal size={16} />
                    高级选项
                    <ChevronDown size={16} className={advanced ? 'rotate-180' : ''} />
                  </button>
                  {advanced && (
                    <div className="fields">
                      <label>
                        上游格式
                        <select {...field('protocol')}>
                          {Object.entries(protocols).map(([k, v]) => (
                            <option key={k} value={k}>
                              {v}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label>
                        认证字段
                        <select {...field('auth')}>
                          {Object.entries(authTypes).map(([k, v]) => (
                            <option key={k} value={k}>
                              {v}
                            </option>
                          ))}
                        </select>
                      </label>
                    </div>
                  )}
                </div>
                {token && (
                  <div className="ok" role="status">
                    <CheckCircle2 size={18} />
                    连接成功，可获取模型列表。
                  </div>
                )}
              </>
            ) : step === 2 ? (
              listing && (
                <>
                  <p className="caption">
                    {config.provider} · {protocols[config.protocol]}
                  </p>
                  <div className="tools">
                    <input
                      type="search"
                      aria-label="搜索模型"
                      placeholder="搜索模型 ID…"
                      value={query}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter') event.preventDefault()
                      }}
                      onChange={(e) => setQuery(e.target.value)}
                    />
                    <span>
                      已选 {selected.length} / {listing.models.length}
                    </span>
                  </div>
                  <div className="model-list">
                    {filtered.length === 0 && <div className="empty">没有找到匹配的模型</div>}
                    {filtered.map((model) => (
                      <label key={model}>
                        <input
                          type="checkbox"
                          checked={selected.includes(model)}
                          disabled={!selected.includes(model) && selected.length >= 20}
                          onChange={(e) =>
                            setSelected(
                              e.target.checked
                                ? [...selected, model]
                                : selected.filter((x) => x !== model),
                            )
                          }
                        />
                        {model}
                      </label>
                    ))}
                  </div>
                  <p className="caption">最多可选 20 个模型，按顺序依次测试。</p>
                </>
              )
            ) : (
              listing &&
              options && (
                <TestOptions
                  sections={listing.sections}
                  channels={listing.channels}
                  value={options}
                  models={selected}
                  onChange={setOptions}
                  onReset={() => setOptions({ ...defaults(listing.sections), channel: options.channel })}
                />
              )
            )}
            {error && <ErrorNotice error={error} />}
            <div className="next-row">
              <Button variant="ghost" type="button" onClick={() => goto(step - 1)}>
                <ArrowLeft size={16} />
                上一步
              </Button>
              <Button
                type="submit"
                disabled={
                  busy ||
                  (step === 2 && !selected.length) ||
                  (step === 3 && !(options?.sections.length && options.channel))
                }
              >
                {busy ? (
                  <LoaderCircle size={16} className="animate-spin" />
                ) : step === 3 ? (
                  <Play size={16} />
                ) : step === 2 ? (
                  <ArrowRight size={16} />
                ) : token ? (
                  <ListFilter size={16} />
                ) : (
                  <Plug size={16} />
                )}
                {step === 3
                  ? busy
                    ? '正在创建…'
                    : '开始测试'
                  : step === 2
                    ? '下一步'
                    : token
                      ? busy
                        ? '正在获取…'
                        : '获取模型列表'
                      : busy
                        ? '正在连接…'
                        : '测试连接'}
              </Button>
            </div>
          </fieldset>
        </form>
      )}
    </>
  )
}
