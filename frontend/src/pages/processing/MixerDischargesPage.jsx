import { useEffect, useRef, useState } from 'react'
import { apiRequest } from '../../api/client'
import { DashboardShell } from '../../components/Layout/DashboardShell'
import { RecyclingSuccessModal } from '../../components/Production/RecyclingSuccessModal'
import { formatNumber, t } from '../../i18n/core'
import { createIdempotencyKey, formatDateTime } from './processingFormat'
import { resolveAvailableId } from './processingSelection'
import './OilFinishingPage.css'

export function MixerDischargesPage({ config, onLogout, token, user }) {
  const endpoint = `/api${config.path}/`
  const [type, setType] = useState(() => Object.keys(config.types)[0])
  const [mixers, setMixers] = useState(null)
  const [selectedMixerId, setSelectedMixerId] = useState('')
  const [quantity, setQuantity] = useState('')
  const [error, setError] = useState('')
  const [referenceError, setReferenceError] = useState('')
  const [saved, setSaved] = useState(null)
  const [submitting, setSubmitting] = useState(false)
  const pending = useRef(false)
  const requestKey = useRef(null)
  const options = mixers || []
  const mixerId = mixers ? resolveAvailableId(selectedMixerId, options) : selectedMixerId
  if (mixerId !== selectedMixerId) setSelectedMixerId(mixerId)
  const canCreate = user?.is_admin || user?.access?.[config.moduleCode]?.includes('create')
  const canSubmit = Boolean(mixerId && Number.isFinite(Number(quantity)) && Number(quantity) > 0)
  const amountLabel = `${t('Количество')}, ${t(config.types[type].unit)}`
  const title = t(config.label)

  useEffect(() => {
    const controller = new AbortController()
    apiRequest(endpoint, token, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setMixers(data.mixers) })
      .catch((failure) => { if (!controller.signal.aborted) setReferenceError(failure.message) })
    return () => controller.abort()
  }, [endpoint, token])

  function clearFeedback() {
    requestKey.current = null
    setError('')
    setSaved(null)
  }

  function switchType(nextType) {
    if (type === nextType) return
    setType(nextType)
    setQuantity('')
    clearFeedback()
  }

  async function submit(event) {
    event.preventDefault()
    if (!canCreate || pending.current || !canSubmit) return
    pending.current = true
    setSubmitting(true)
    setError('')
    requestKey.current ||= createIdempotencyKey()
    try {
      const result = await apiRequest(endpoint, token, {
        method: 'POST',
        body: JSON.stringify({
          mixer_id: Number(mixerId), discharge_type: type, quantity, idempotency_key: requestKey.current,
        }),
      })
      setSaved(result)
      setQuantity('')
      requestKey.current = null
    } catch (failure) {
      setError(failure.message)
    } finally {
      pending.current = false
      setSubmitting(false)
    }
  }

  return (
    <DashboardShell title={title} onLogout={onLogout} user={user}>
      <section className="page-title access-page-title">
        <h1>{title}</h1>
        <p>{t('Выгрузка не меняет остатки масла и склада.')}</p>
      </section>
      {(referenceError || error) && <p className="access-error" role="alert">{t(referenceError || error)}</p>}
      <section className="access-grid">
        <article className="access-card">
          {Object.keys(config.types).length > 1 && <div className="production-mode-options" role="group" aria-label={t('Вид выгрузки')}>
            {Object.entries(config.types).map(([code, discharge]) => (
              <button
                key={code} type="button" className={code === type ? undefined : 'secondary-button'}
                aria-pressed={code === type} disabled={submitting} onClick={() => switchType(code)}
              >{t(discharge.label)}</button>
            ))}
          </div>}
          {!mixers && !referenceError && <p className="empty-state">{t('Загрузка…')}</p>}
          {mixers && !options.length && <p className="empty-state">{t(config.noMixers)}</p>}
          {canCreate && <form className="crud-form" onSubmit={submit}>
            <fieldset className="oil-finishing-fields" disabled={submitting || !options.length}>
              <select
                aria-label={t(config.mixerLabel)} required value={mixerId}
                onChange={(event) => { setSelectedMixerId(event.target.value); clearFeedback() }}
              >
                <option value="">{t(config.chooseMixer)}</option>
                {options.map((mixer) => <option key={mixer.id} value={mixer.id}>{t(mixer.name)}</option>)}
              </select>
              <input
                aria-label={amountLabel} placeholder={amountLabel}
                type="number" min="0.001" max="99999999999.999" step="0.001" required value={quantity}
                onChange={(event) => { setQuantity(event.target.value); clearFeedback() }}
              />
              <div className="form-actions">
                <button type="submit" disabled={!canSubmit}>
                  {t(submitting ? 'Выполняется...' : 'Записать выгрузку')}
                </button>
              </div>
            </fieldset>
          </form>}
        </article>
      </section>
      {saved && <RecyclingSuccessModal title={t('Выгрузка записана')} user={user} onClose={() => setSaved(null)}>
        <span>{t(saved.mixer_name)} · {t(config.types[saved.discharge_type].label)}</span>
        <strong>{formatNumber(saved.quantity, { maximumFractionDigits: 3 })} {t(saved.quantity_unit)}</strong>
        <small>{formatDateTime(saved.created_at)}</small>
      </RecyclingSuccessModal>}
    </DashboardShell>
  )
}
