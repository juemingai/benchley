/**
 * 被测平台的凭据按任务保存在本浏览器，供复测时复用。
 * 仅在批准复测，或会话已设为自动执行时，随请求发送给后端。
 */
export type Credentials = { api_key: string; headers: Record<string, string> }

const PREFIX = 'benchley-credentials-'

/** 返回是否保存成功。隐私模式或空间不足时可能失败，届时复测前需要重新填写。 */
export function saveCredentials(task: string, value: Credentials) {
  try {
    localStorage.setItem(PREFIX + task, JSON.stringify(value))
    return true
  } catch {
    return false
  }
}

export function loadCredentials(task: string): Credentials | undefined {
  try {
    const value = JSON.parse(localStorage.getItem(PREFIX + task) ?? 'null')
    return value && typeof value.api_key === 'string' && value.api_key
      ? { api_key: value.api_key, headers: value.headers ?? {} }
      : undefined
  } catch {
    return undefined
  }
}

const savedKeys = () => Object.keys(localStorage).filter((k) => k.startsWith(PREFIX))

export function countCredentials() {
  try {
    return savedKeys().length
  } catch {
    return 0
  }
}

export function clearCredentials() {
  try {
    savedKeys().forEach((k) => localStorage.removeItem(k))
  } catch {
    // 存储不可用时没有可清除的内容。
  }
}

/** 凭据是否包含任务要求的全部自定义请求头。 */
export function complete(value: Credentials | undefined, headerNames: string[]) {
  const names = Object.keys(value?.headers ?? {}).map((k) => k.toLowerCase())
  return !!value && headerNames.every((h) => names.includes(h.toLowerCase()))
}

/**
 * 避免把凭据误发给解读模型。API Key 不论长短都替换。
 * 请求头可能是「1」这类短值，与后端一致，只替换 6 位及以上的，以免改乱正文。
 */
export function redact(text: string, value: Credentials | undefined) {
  if (!value) return text
  const headers = Object.values(value.headers).filter((v) => v.length >= 6)
  return [value.api_key, ...headers].reduce(
    (result, secret) => result.replaceAll(secret, '[已隐藏]'),
    text,
  )
}
