import { useRef, useState, useSyncExternalStore } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { ArrowUpRight, Github, History, Menu, Moon, Settings, SquarePlus, Sun, X } from 'lucide-react'
import logo from '../../assets/benchley.svg'
import darkLogo from '../../assets/benchley-dark.svg'
import { Button } from './ui'

const wide = window.matchMedia('(min-width: 960px)')
function subscribe(notify: () => void) {
  wide.addEventListener('change', notify)
  return () => wide.removeEventListener('change', notify)
}
const isWide = () => wide.matches

export default function Navigation({ page }: { page: 'new' | 'history' | 'settings' }) {
  const desktop = useSyncExternalStore(subscribe, isWide)
  const [dark, setDark] = useState(document.documentElement.dataset.theme === 'dark')
  const navigating = useRef(false)

  function toggleTheme() {
    const theme = dark ? 'light' : 'dark'
    document.documentElement.dataset.theme = theme
    localStorage.setItem('benchley-theme', theme)
    setDark(!dark)
  }

  const brand = <img width="148" height="32" alt="Benchley" src={dark ? darkLogo : logo} />
  const themeLabel = dark ? '切换至浅色' : '切换至深色'
  const themeIcon = dark ? <Sun size={19} aria-hidden /> : <Moon size={19} aria-hidden />

  function link(href: string, content: React.ReactNode, active?: boolean) {
    const anchor = (
      <a href={href} aria-current={active ? 'page' : undefined}>
        {content}
      </a>
    )
    return desktop ? (
      anchor
    ) : (
      <Dialog.Close
        asChild
        onClick={() => {
          navigating.current = true
        }}
      >
        {anchor}
      </Dialog.Close>
    )
  }

  const menu = (
    <>
      <div className="sidebar-brand">
        {link('#new', brand)}
        {!desktop && (
          <Dialog.Close asChild>
            <Button variant="ghost" size="icon" aria-label="关闭菜单">
              <X size={20} aria-hidden />
            </Button>
          </Dialog.Close>
        )}
      </div>
      <nav aria-label="主导航">
        {link(
          '#new',
          <>
            <SquarePlus size={19} aria-hidden />
            新建任务
          </>,
          page === 'new',
        )}
        {link(
          '#history',
          <>
            <History size={19} aria-hidden />
            历史任务
          </>,
          page === 'history',
        )}
        {link(
          '#settings',
          <>
            <Settings size={19} aria-hidden />
            设置
          </>,
          page === 'settings',
        )}
      </nav>
      <div className="sidebar-tools">
        <a href="https://github.com/juemingai/benchley" target="_blank" rel="noreferrer">
          <Github size={19} aria-hidden />
          GitHub 仓库
          <ArrowUpRight className="ml-auto" size={16} aria-hidden />
        </a>
        <button onClick={toggleTheme}>
          {themeIcon}
          {themeLabel}
        </button>
      </div>
    </>
  )

  if (desktop) return <aside className="sidebar">{menu}</aside>

  return (
    <header className="mobile-header">
      <Dialog.Root>
        <Dialog.Trigger asChild>
          <Button variant="ghost" size="icon" aria-label="打开菜单">
            <Menu size={21} aria-hidden />
          </Button>
        </Dialog.Trigger>
        <Dialog.Portal>
          <Dialog.Overlay className="overlay" />
          <Dialog.Content
            className="sidebar menu-drawer"
            aria-describedby={undefined}
            onCloseAutoFocus={(event) => {
              if (!navigating.current) return
              navigating.current = false
              event.preventDefault()
              document.getElementById('main')?.focus({ preventScroll: true })
            }}
          >
            <Dialog.Title className="sr-only">任务菜单</Dialog.Title>
            {menu}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
      <a href="#new">{brand}</a>
      <Button variant="ghost" size="icon" aria-label={themeLabel} onClick={toggleTheme}>
        {themeIcon}
      </Button>
    </header>
  )
}
