import { t } from '../../i18n/core'
import { Modal } from './Modal'

export function BalanceWarningModal({ confirmation }) {
  if (!confirmation) return null
  const { warnings, onClose, onConfirm } = confirmation
  return <Modal title={t('Провести движение с отклонением?')} onClose={onClose} manageFocus>
    <div className="confirm-modal-body">
      {warnings.map((warning) => <p key={warning}>{t(warning)}</p>)}
    </div>
    <div className="form-actions">
      <button type="button" onClick={onConfirm}>{t('Подтвердить движение')}</button>
      <button className="secondary-button" type="button" onClick={onClose}>{t('Отмена')}</button>
    </div>
  </Modal>
}
