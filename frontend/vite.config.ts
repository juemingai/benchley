import { defineConfig } from 'vite'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [tailwindcss()],
  server: {
    // 保留浏览器访问的主机与端口，让后端能对照 Origin 检查同源请求。
    proxy: { '/api': { target: 'http://127.0.0.1:8000', changeOrigin: false } },
    fs: { allow: ['.', '../assets'] },
  },
})
