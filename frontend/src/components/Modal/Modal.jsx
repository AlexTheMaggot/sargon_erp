import { useEffect, useRef } from 'react'
import { t } from '../../i18n/core'

const focusable = 'button:not(:disabled), a[href], input:not(:disabled):not([type="hidden"]), select:not(:disabled), textarea:not(:disabled), [tabindex]'

export function Modal({ children, title, onClose, className, manageFocus = false, showCloseButton = true }) {
  const cardRef = useRef(null)

  useEffect(() => {
    if (!manageFocus) return undefined
    const trigger = document.activeElement
    cardRef.current?.focus({ preventScroll: true })
    return () => {
      if (trigger?.isConnected) trigger.focus({ preventScroll: true })
    }
  }, [manageFocus])

  function handleKeyDown(event) {
    if (event.key === 'Escape' && onClose && !event.defaultPrevented) {
      event.preventDefault()
      event.stopPropagation()
      onClose()
      return
    }
    if (event.key !== 'Tab' || event.defaultPrevented) return
    const card = event.currentTarget
    const controls = [...card.querySelectorAll(focusable)].filter((element) => element.tabIndex >= 0 && element.getClientRects().length)
    const first = controls[0]
    const last = controls.at(-1)
    const active = document.activeElement
    if (!first || (event.shiftKey ? active === first || active === card : active === last)) {
      event.preventDefault()
      const next = event.shiftKey ? last : first
      next?.focus()
    }
  }

  return (
    <div className="modal-overlay" role="presentation" onMouseDown={onClose}>
      <div
        className={['modal-card', className].filter(Boolean).join(' ')}
        ref={cardRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="modal-title"
        tabIndex={manageFocus ? -1 : undefined}
        onKeyDown={manageFocus ? handleKeyDown : undefined}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="modal-header">
          <h3 id="modal-title">{title}</h3>
          {showCloseButton && <button className="modal-close" type="button" aria-label={t('Закрыть окно')} disabled={manageFocus && !onClose} onClick={onClose}>
            ×
          </button>}
        </div>
        {children}
      </div>
    </div>
  )
}

export function DeleteConfirmModal({ entityName, itemName, onCancel, onConfirm }) {
  return (
    <Modal title={t`Удалить ${entityName}?`} onClose={onCancel}>
      <div className="confirm-modal-body">
        <p>{t('Это действие нельзя отменить.')}</p>
        <strong>{itemName}</strong>
      </div>
      <div className="form-actions">
        <button className="danger-button" type="button" onClick={onConfirm}>{t('Удалить')}</button>
        <button className="secondary-button" type="button" onClick={onCancel}>{t('Отмена')}</button>
      </div>
    </Modal>
  )
}
