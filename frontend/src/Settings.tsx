import { useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { CheckCircle2, Eye, EyeOff, LoaderCircle, Plus, RotateCcw, X } from 'lucide-react'
import {
  api,
  apiFormats,
  authTypes,
  reasoningLevels,
  type ModelProvider,
  type ModelSetting,
} from './api'
import { clearCredentials, countCredentials } from './credentials'
import ReaderSelect, { useModelSettings } from './ReaderSelect'
import { Button, ErrorNotice } from './ui'

type ModelRow = { id: string; context: string; output: string; levels: string[] }
type HeaderRow = { name: string; value: string }
const blank = (id = ''): ModelRow => ({ id, context: '256000', output: '128000', levels: [] })
const toRow = (m: ModelSetting): ModelRow => ({
  id: m.id,
  context: String(m.context_window),
  output: String(m.max_output_tokens),
  levels: m.reasoning_levels,
})

function ModelPicker({
  ids,
  added,
  close,
  add,
}: {
  ids: string[]
  added: Set<string>
  close: () => void
  add: (ids: string[]) => void
}) {
  const [query, setQuery] = useState('')
  const [picked, setPicked] = useState<string[]>([])
  const shown = ids.filter((id) => id.toLowerCase().includes(query.trim().toLowerCase()))
  return (
    <Dialog.Root open onOpenChange={(open) => !open && close()}>
      <Dialog.Portal>
        <Dialog.Overlay className="overlay" />
        <Dialog.Content className="modal" aria-describedby={undefined}>
          <Dialog.Title>选择要添加的模型</Dialog.Title>
          <div className="tools">
            <input
              type="search"
              aria-label="筛选模型"
              placeholder="搜索模型 ID…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <span>已选 {picked.length}</span>
          </div>
          <div className="model-list">
            {!shown.length && <div className="empty">没有匹配的模型</div>}
            {shown.map((id) => (
              <label key={id}>
                <input
                  type="checkbox"
                  disabled={added.has(id)}
                  checked={added.has(id) || picked.includes(id)}
                  onChange={(e) =>
                    setPicked(e.target.checked ? [...picked, id] : picked.filter((x) => x !== id))
                  }
                />
                {id}
                {added.has(id) && <small>已添加</small>}
              </label>
            ))}
          </div>
          <div className="actions">
            <Button variant="ghost" type="button" onClick={close}>
              取消
            </Button>
            <Button type="button" disabled={!picked.length} onClick={() => add(picked)}>
              添加所选
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

function ProviderForm({
  provider,
  done,
}: {
  provider?: ModelProvider
  done: (changed: boolean) => void
}) {
  const [name, setName] = useState(provider?.name ?? '')
  const [format, setFormat] = useState<keyof typeof apiFormats>(provider?.format ?? 'anthropic')
  const [baseUrl, setBaseUrl] = useState(provider?.base_url ?? '')
  const [auth, setAuth] = useState<keyof typeof authTypes>(provider?.auth ?? 'bearer')
  const [key, setKey] = useState('')
  const [showKey, setShowKey] = useState(false)
  const [headers, setHeaders] = useState<HeaderRow[]>(
    provider?.header_names.map((name) => ({ name, value: '' })) ?? [],
  )
  const [models, setModels] = useState<ModelRow[]>(provider?.models.map(toRow) ?? [blank()])
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [fetched, setFetched] = useState<string[]>()

  const connection = () => ({ format, base_url: baseUrl, auth, api_key: key, headers })
  async function run(action: string, work: () => Promise<void>) {
    setBusy(action)
    setError('')
    setNotice('')
    try {
      await work()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy('')
    }
  }
  const probe = () => ({ ...connection(), id: provider?.id ?? null })
  const patch = (i: number, change: Partial<ModelRow>) =>
    setModels(models.map((m, n) => (n === i ? { ...m, ...change } : m)))

  function submit(event: React.FormEvent) {
    event.preventDefault()
    void run('save', async () => {
      await api('settings/models' + (provider ? '/' + provider.id : ''), {
        ...connection(),
        name,
        models: models.map((m) => ({
          id: m.id,
          context_window: Number(m.context),
          max_output_tokens: Number(m.output),
          reasoning_levels: m.levels,
        })),
      })
      done(true)
    })
  }
  const spinner = (action: string) =>
    busy === action && <LoaderCircle size={15} className="animate-spin" />

  return (
    <form onSubmit={submit} autoComplete="off">
      <fieldset disabled={!!busy}>
        <div className="fields">
          <label>
            提供商名称 <small>选填</small>
            <input value={name} maxLength={100} onChange={(e) => setName(e.target.value)} />
          </label>
          <label>
            API 格式
            <select
              value={format}
              onChange={(e) => setFormat(e.target.value as keyof typeof apiFormats)}
            >
              {Object.entries(apiFormats).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label className="wide">
            接口地址 {format === 'gemini' ? <small>选填，默认官方地址</small> : <em>*</em>}
            <input
              type="url"
              spellCheck={false}
              required={format !== 'gemini'}
              placeholder="https://api.example.com"
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
            />
          </label>
          <div>
            <label htmlFor="reader-key">API Key {!provider && <em>*</em>}</label>
            <div className="key-input">
              <input
                id="reader-key"
                type={showKey ? 'text' : 'password'}
                autoComplete="new-password"
                spellCheck={false}
                required={!provider}
                placeholder={provider ? '留空保留已保存的密钥' : '输入 API Key…'}
                value={key}
                onChange={(e) => setKey(e.target.value)}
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
          </div>
          {format === 'anthropic' && (
            <label>
              认证字段
              <select value={auth} onChange={(e) => setAuth(e.target.value as typeof auth)}>
                {Object.entries(authTypes).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          )}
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
                onClick={() => setHeaders([...headers, { name: '', value: '' }])}
              >
                <Plus size={15} />
                添加请求头
              </Button>
            </div>
            {headers.map((h, i) => (
              <div className="header-inputs" key={i}>
                {(['name', 'value'] as const).map((field) => (
                  <input
                    key={field}
                    type={field === 'name' ? 'text' : 'password'}
                    autoComplete="new-password"
                    spellCheck={false}
                    required={field === 'name' || !provider?.header_names.includes(h.name)}
                    aria-label={(field === 'name' ? '请求头名称 ' : '请求头值 ') + (i + 1)}
                    placeholder={
                      field === 'name'
                        ? '名称'
                        : provider?.header_names.includes(h.name)
                          ? '留空沿用已保存的值'
                          : '值'
                    }
                    value={h[field]}
                    onChange={(e) =>
                      setHeaders(
                        headers.map((v, n) => (n === i ? { ...v, [field]: e.target.value } : v)),
                      )
                    }
                  />
                ))}
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={'移除请求头 ' + (i + 1)}
                  onClick={() => setHeaders(headers.filter((_, n) => n !== i))}
                >
                  <X size={16} />
                </Button>
              </div>
            ))}
          </div>
        </div>

        {models.map((model, i) => (
          <div className="model-card" role="group" aria-label={'模型 ' + (i + 1)} key={i}>
            <div className="sectionhead">
              <h3>模型 {i + 1}</h3>
              <span>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={'重置模型 ' + (i + 1) + ' 参数'}
                  onClick={() => patch(i, blank(model.id))}
                >
                  <RotateCcw size={15} />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={'移除模型 ' + (i + 1)}
                  disabled={models.length === 1}
                  onClick={() => setModels(models.filter((_, n) => n !== i))}
                >
                  <X size={16} />
                </Button>
              </span>
            </div>
            <div className="fields">
              <label className="wide">
                模型名称 <em>*</em>
                <input
                  required
                  spellCheck={false}
                  placeholder="输入服务商提供的模型 ID"
                  value={model.id}
                  onChange={(e) => patch(i, { id: e.target.value })}
                />
              </label>
              <label>
                上下文窗口
                <input
                  type="number"
                  min={1}
                  required
                  value={model.context}
                  onChange={(e) => patch(i, { context: e.target.value })}
                />
              </label>
              <label>
                最大输出 Token
                <input
                  type="number"
                  min={1}
                  required
                  value={model.output}
                  onChange={(e) => patch(i, { output: e.target.value })}
                />
              </label>
              <div className="wide levels">
                <span className="field-label">
                  推理等级 <small>选填，勾选该模型支持的档位</small>
                </span>
                {reasoningLevels.map((level) => (
                  <label key={level}>
                    <input
                      type="checkbox"
                      checked={model.levels.includes(level)}
                      onChange={(e) =>
                        patch(i, {
                          levels: reasoningLevels.filter((l) =>
                            l === level ? e.target.checked : model.levels.includes(l),
                          ),
                        })
                      }
                    />
                    {level}
                  </label>
                ))}
              </div>
            </div>
          </div>
        ))}
        <div className="actions start">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setModels([...models, blank()])}
          >
            <Plus size={15} />
            添加模型
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() =>
              void run('fetch', async () => {
                const data = await api<{ models: string[] }>('settings/models/fetch', probe())
                setFetched(data.models)
              })
            }
          >
            {spinner('fetch')}从接口拉取
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() =>
              void run('test', async () => {
                await api('settings/models/test', probe())
                setNotice('连接成功')
              })
            }
          >
            {spinner('test')}测试连接
          </Button>
        </div>
        {notice && (
          <div className="ok" role="status">
            <CheckCircle2 size={18} />
            {notice}
          </div>
        )}
        {error && <ErrorNotice error={error} />}
        <p className="caption">生成解读需要模型支持工具调用。密钥加密后保存在本服务的数据目录。</p>
        <div className="actions start divided">
          <Button type="button" variant="outline" onClick={() => done(false)}>
            取消
          </Button>
          <Button type="submit">
            {spinner('save')}
            保存
          </Button>
          {provider && (
            <Button
              type="button"
              variant="ghost"
              className="danger"
              onClick={() => {
                if (confirm(`删除供应商“${provider.name}”？此操作不可撤销。`))
                  void run('delete', async () => {
                    await api('settings/models/' + provider.id + '/delete', {})
                    done(true)
                  })
              }}
            >
              删除此供应商
            </Button>
          )}
        </div>
      </fieldset>
      {fetched && (
        <ModelPicker
          ids={fetched}
          added={new Set(models.map((m) => m.id.trim()))}
          close={() => setFetched(undefined)}
          add={(ids) => {
            setModels([...models.filter((m) => m.id.trim()), ...ids.map((id) => blank(id))])
            setFetched(undefined)
          }}
        />
      )}
    </form>
  )
}

export default function Settings() {
  const { data, error, load } = useModelSettings()
  // undefined 为列表，null 为新增。
  const [editing, edit] = useState<ModelProvider | null>()
  const [failure, setFailure] = useState('')
  async function toggle(id: number) {
    try {
      await api('settings/models/' + id + '/toggle', {})
      setFailure('')
      await load()
    } catch (e) {
      setFailure((e as Error).message)
    }
  }
  return (
    <section>
      <div className="sectionhead wizard-head">
        <h1>设置</h1>
      </div>
      {(error || failure) && <ErrorNotice error={error || failure} retry={load} />}
      <div className="panel stage">
        <h2>文本模型接入</h2>
        <p className="caption">配置用于生成“报告解读”的文本模型。请求由本服务直接发送给提供商。</p>
        {editing !== undefined ? (
          <ProviderForm
            key={editing?.id ?? 'new'}
            provider={editing ?? undefined}
            done={(changed) => {
              edit(undefined)
              if (changed) void load()
            }}
          />
        ) : !data ? (
          !error && (
            <p className="empty" role="status">
              正在读取配置…
            </p>
          )
        ) : (
          <>
            {data.reader && <ReaderSelect settings={data} onSaved={load} />}
            <div className="actions start">
              <Button variant="outline" onClick={() => edit(null)}>
                <Plus size={16} />
                添加供应商
              </Button>
            </div>
            {!data.providers.length && <p className="empty">还没有接入任何模型</p>}
            {data.providers.map((p) => (
              <div className="provider-card" key={p.id}>
                <div>
                  <strong>{p.name}</strong> <small>{apiFormats[p.format]}</small>
                  <p className="caption">
                    {p.base_url} · {p.models.length} 个模型
                  </p>
                </div>
                <label>
                  <input
                    type="checkbox"
                    role="switch"
                    checked={p.enabled}
                    aria-label={'启用供应商 ' + p.name}
                    onChange={() => void toggle(p.id)}
                  />
                  启用
                </label>
                <Button variant="outline" size="sm" onClick={() => edit(p)}>
                  编辑
                </Button>
              </div>
            ))}
          </>
        )}
      </div>
      <SavedKeys />
    </section>
  )
}

/** 新建任务时保存在本浏览器的凭据。 */
function SavedKeys() {
  const [count, setCount] = useState(countCredentials)
  return (
    <div className="panel stage saved-keys">
      <h2>被测平台的 API Key</h2>
      <p className="caption">
        新建任务时填写的 API Key 和自定义请求头以明文保存在本浏览器，供 AI
        复测时使用。只在你批准复测或允许自动执行时发送给本服务，服务端不保存。
      </p>
      <div className="actions start">
        <Button
          variant="outline"
          disabled={!count}
          onClick={() => {
            if (!confirm('清除后，再次复测时需要重新填写 API Key。确定清除？')) return
            clearCredentials()
            setCount(countCredentials())
          }}
        >
          清除本浏览器保存的 Key
        </Button>
        <span className="caption" role="status">
          {count ? `已保存 ${count} 个任务的 Key` : '没有保存的 Key'}
        </span>
      </div>
    </div>
  )
}
