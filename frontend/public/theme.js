// 在页面渲染前设置主题，避免闪烁。单独成文件是因为 CSP 禁止内联脚本。
try {
  document.documentElement.dataset.theme = localStorage.getItem('benchley-theme') || 'light'
} catch {
  document.documentElement.dataset.theme = 'light'
}
