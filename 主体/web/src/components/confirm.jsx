import { createContext, useCallback, useContext, useMemo, useState } from 'react'
import { AlertTriangle } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'

const ConfirmContext = createContext(null)

// 命令式确认框，替代 ElMessageBox.confirm / prompt
export function ConfirmProvider({ children }) {
  const [state, setState] = useState(null)
  const [value, setValue] = useState('')

  const confirm = useCallback(
    (opts) =>
      new Promise((resolve) => {
        setState({ ...(typeof opts === 'string' ? { title: opts } : opts), mode: 'confirm', resolve })
      }),
    [],
  )

  const prompt = useCallback(
    (opts) =>
      new Promise((resolve) => {
        const o = typeof opts === 'string' ? { title: opts } : opts
        setValue(o.defaultValue ?? '')
        setState({ ...o, mode: 'prompt', resolve })
      }),
    [],
  )

  const close = useCallback(
    (result) => {
      state?.resolve(result)
      setState(null)
    },
    [state],
  )

  const api = useMemo(() => ({ confirm, prompt }), [confirm, prompt])

  return (
    <ConfirmContext.Provider value={api}>
      {children}
      <Dialog
        open={!!state}
        onOpenChange={(open) => {
          if (!open) close(state?.mode === 'prompt' ? null : false)
        }}
      >
        {state && (
          <DialogContent className="sm:max-w-md" showCloseButton={false}>
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2">
                {state.destructive && <AlertTriangle className="size-4 shrink-0 text-destructive" />}
                <span>{state.title}</span>
              </DialogTitle>
              {state.description && <DialogDescription className="text-pretty">{state.description}</DialogDescription>}
            </DialogHeader>
            {state.mode === 'prompt' && (
              <div className="space-y-2">
                <Input
                  autoFocus
                  value={value}
                  placeholder={state.placeholder || ''}
                  onChange={(e) => setValue(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') close(value)
                    if (e.key === 'Escape') close(null)
                  }}
                />
                {Array.isArray(state.presets) && state.presets.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {state.presets.map((p) => (
                      <button
                        key={p}
                        type="button"
                        onClick={() => setValue(p)}
                        className="rounded-md border bg-muted/50 px-2 py-0.5 text-[11px] text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                      >
                        {p}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
            <DialogFooter>
              <Button variant="outline" onClick={() => close(state.mode === 'prompt' ? null : false)}>
                {state.cancelText || '取消'}
              </Button>
              <Button
                autoFocus={state.mode === 'confirm' && !state.destructive}
                variant={state.destructive ? 'destructive' : 'default'}
                onClick={() => close(state.mode === 'prompt' ? value : true)}
              >
                {state.confirmText || '确认'}
              </Button>
            </DialogFooter>
          </DialogContent>
        )}
      </Dialog>
    </ConfirmContext.Provider>
  )
}

export function useConfirm() {
  const ctx = useContext(ConfirmContext)
  if (!ctx) throw new Error('useConfirm 必须在 ConfirmProvider 内使用')
  return ctx
}
