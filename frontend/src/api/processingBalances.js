import { t } from '../i18n/core'
import { apiRequest } from './client'

export function formatBalanceWarnings(warnings) {
  return (warnings || []).map((warning) => t(warning)).join(' ')
}

export function submitProcessingMovement(url, token, form) {
  return apiRequest(url, token, {
    method: 'POST', body: JSON.stringify({ ...form, confirm_balance_warnings: true }),
  })
}
