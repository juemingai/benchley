import { lazy, Suspense, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import Navigation from './Navigation'
import { History } from './ui'
import Settings from './Settings'
import Wizard from './Wizard'
import './style.css'

const Report = lazy(() => import('./Report'))
function App() {
  const [route, setRoute] = useState(location.hash)
  const [page, id] = route.split('/')
  const history = page === '#history',
    task = page === '#task' && /^[0-9a-f]{32}$/.test(id),
    settings = page === '#settings'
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
    const title = task ? '任务详情' : history ? '历史任务' : settings ? '设置' : '新建任务'
    document.title = title + ' · Benchley 同卷'
  }, [history, task, settings])
  return (
    <>
      <a
        className="skip-link sr-only focus:not-sr-only"
        href="#main"
        onClick={(e) => {
          e.preventDefault()
          document.getElementById('main')?.focus()
        }}
      >
        跳到主内容
      </a>
      <Navigation page={history || task ? 'history' : settings ? 'settings' : 'new'} />
      <main id="main" tabIndex={-1}>
        <Suspense fallback={<p role="status">正在加载…</p>}>
          {task ? (
            <Report key={id} id={id} />
          ) : history ? (
            <History />
          ) : settings ? (
            <Settings />
          ) : (
            <Wizard />
          )}
        </Suspense>
      </main>
    </>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
