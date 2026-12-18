import { t } from '../i18n/core'
import { apiRequest } from './client'

export function formatBalanceWarnings(warnings) {
  return (warnings || []).map((warning) => t(warning)).join(' ')
}

export async function submitProcessingMovement(url, token, form) {
  const send = (confirmed) => apiRequest(url, token, {
    method: 'POST', body: JSON.stringify({ ...form, confirm_balance_warnings: confirmed }),
  })
  try {
    return await send(false)
  } catch (error) {
    if (!error.balanceWarnings?.length) throw error
    if (!window.confirm(`${formatBalanceWarnings(error.balanceWarnings)}\n${t('Провести движение с отклонением?')}`)) return null
    return send(true)
  }
}
