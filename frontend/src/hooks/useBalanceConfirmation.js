import { useEffect, useRef, useState } from 'react'

export function useBalanceConfirmation(scope) {
  const [warnings, setWarnings] = useState(null)
  const pending = useRef(null)
  const active = useRef(false)

  useEffect(() => {
    active.current = true
    return () => {
      active.current = false
      pending.current?.(false)
      pending.current = null
    }
  }, [scope])

  function confirmWarnings(items) {
    if (!active.current || pending.current) return Promise.resolve(false)
    return new Promise((resolve) => {
      pending.current = resolve
      setWarnings(items)
    })
  }

  function finish(confirmed) {
    const resolve = pending.current
    pending.current = null
    setWarnings(null)
    resolve?.(confirmed)
  }

  return { confirmWarnings, balanceConfirmation: warnings && {
    warnings, onConfirm: () => finish(true), onClose: () => finish(false),
  } }
}
