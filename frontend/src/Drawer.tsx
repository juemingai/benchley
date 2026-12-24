import { useState, type ReactNode } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { X } from 'lucide-react'
import { Button } from './ui'

/** 从右侧滑出的详情，关闭后焦点回到打开它的元素。 */
export default function Drawer({
  head,
  title,
  description,
  close,
  children,
}: {
  head: ReactNode
  title: string
  description: ReactNode
  close: () => void
  children: ReactNode
}) {
  const [opener] = useState(() => document.activeElement)
  return (
    <Dialog.Root open onOpenChange={(open) => !open && close()}>
      <Dialog.Portal>
        <Dialog.Overlay className="overlay" />
        <Dialog.Content
          className="drawer"
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            if (opener instanceof HTMLElement) opener.focus({ preventScroll: true })
          }}
        >
          <div className="sectionhead drawer-top">
            <span className="flex gap-3 items-center">{head}</span>
            <Dialog.Close asChild>
              <Button size="icon" variant="ghost" aria-label="关闭详情">
                <X size={20} />
              </Button>
            </Dialog.Close>
          </div>
          <Dialog.Title>{title}</Dialog.Title>
          <Dialog.Description className="caption">{description}</Dialog.Description>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
