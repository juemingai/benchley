import { lazy, Suspense, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { FlaskConical, History as Clock, Moon, Sun, Github } from 'lucide-react'
import logo from '../../assets/benchley.svg'
import darkLogo from '../../assets/benchley-dark.svg'
import { History, Button } from './ui'
import Wizard from './Wizard'
import './style.css'

const Report = lazy(() => import('./Report'))
function App() {
  const [route, setRoute] = useState(location.hash)
  const [dark, setDark] = useState(document.documentElement.dataset.theme === 'dark')
  const [page, id] = route.split('/')
  const history = page === '#history',
    task = page === '#task' && /^[0-9a-f]{32}$/.test(id)
  useEffect(() => {
    function navigate() {
      setRoute(location.hash)
      window.scrollTo(0, 0)
      document.getElementById('main')?.focus({ preventScroll: true })
    }
    window.addEventListener('hashchange', navigate)
    return () => window.removeEventListener('hashchange', navigate)
  }, [])
  useEffect(() => {
    document.title = (task ? '任务详情' : history ? '历史任务' : '新建测试') + ' · Benchley 同卷'
  }, [history, task])
  function toggle() {
    const theme = dark ? 'light' : 'dark'
    document.documentElement.dataset.theme = theme
    localStorage.setItem('benchley-theme', theme)
    setDark(!dark)
  }
  return (
    <>
      <a
        className="sr-only focus:not-sr-only"
        href="#main"
        onClick={(e) => {
          e.preventDefault()
          document.getElementById('main')?.focus()
        }}
      >
        跳到主内容
      </a>
      <header>
        <div className="topbar">
          <a href="#new" className="logo">
            <img width="148" height="32" alt="Benchley" src={dark ? darkLogo : logo} />
          </a>
          <nav aria-label="主导航">
            <a href="#new" aria-current={!history && !task ? 'page' : undefined}>
              <FlaskConical />
              新建测试
            </a>
            <a href="#history" aria-current={history || task ? 'page' : undefined}>
              <Clock />
              历史任务
            </a>
          </nav>
          <div className="actions">
            <Button asChild variant="ghost" size="icon">
              <a
                href="https://github.com/juemingai/benchley"
                target="_blank"
                rel="noreferrer"
                aria-label="GitHub 仓库"
              >
                <Github size={19} />
              </a>
            </Button>
            <Button
              variant="ghost"
              size="icon"
              aria-label={dark ? '切换至浅色' : '切换至深色'}
              onClick={toggle}
            >
              {dark ? <Sun size={19} /> : <Moon size={19} />}
            </Button>
          </div>
        </div>
      </header>
      <main id="main" tabIndex={-1}>
        <Suspense fallback={<p role="status">正在加载…</p>}>
          {task ? <Report key={id} id={id} /> : history ? <History /> : <Wizard />}
        </Suspense>
      </main>
    </>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
