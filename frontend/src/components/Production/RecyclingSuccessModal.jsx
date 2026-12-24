import { useNavigate } from 'react-router'
import { t } from '../../i18n/core'
import { Modal } from '../Modal/Modal'
import './RecyclingSuccessModal.css'

export function RecyclingSuccessModal({ onClose, user }) {
  const navigate = useNavigate()
  const canReturn = Boolean(user?.is_admin || user?.access?.['production-workspace']?.includes('view'))

  function close() {
    onClose()
    if (canReturn) navigate('/production/recycling', { replace: true })
  }

  return (
    <Modal title={t('Движение выполнено')} onClose={close} className="recycling-success-modal" manageFocus showCloseButton={false}>
      <span className="recycling-success-check" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" focusable="false">
          <path d="m5 12 5 5 9-10" />
        </svg>
      </span>
      <button type="button" onClick={close}>{t('Ок')}</button>
    </Modal>
  )
}
