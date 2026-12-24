import { useRef, useState } from 'react'
import { DashboardShell } from '../../components/Layout/DashboardShell'
import { Modal } from '../../components/Modal/Modal'
import { RecyclingSuccessModal } from '../../components/Production/RecyclingSuccessModal'
import { oilFinishingForms } from '../../constants/oilFinishing'
import { emptyOilFinishingForm } from '../../constants/forms'
import { useOilFinishing } from '../../hooks/useOilFinishing'
import { formatNumber, t } from '../../i18n/core'
import { createIdempotencyKey } from './processingFormat'
import { reconcileProcessingSelections, resolveAvailableId } from './processingSelection'
import './OilFinishingPage.css'

function volume(value) {
  return `${formatNumber(value, { maximumFractionDigits: 3 })} ${t('л')}`
}

export function OilFinishingPage({ onLogout, step, token, user }) {
  const config = oilFinishingForms[step]
  const { fromExpander, fieldPrompts, viaFilter } = config
  const [form, setForm] = useState(emptyOilFinishingForm)
  const [success, setSuccess] = useState(false)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [chooseProduct, setChooseProduct] = useState(false)
  const pending = useRef(false)
  const requestKey = useRef(null)
  const { sources, destinations, filterName, lineProduct, error, submit } = useOilFinishing(token, step)
  const canCreate = user?.is_admin || user?.access?.[step]?.includes('create')
  const availableSources = sources.filter((item) => item.is_active && (!lineProduct || !item.oil_product || item.oil_product === lineProduct))
  const sourceId = fromExpander ? '' : resolveAvailableId(form.source_id, availableSources)
  const source = availableSources.find((item) => String(item.id) === sourceId)
  const outputProduct = fromExpander ? 'diesel' : source?.oil_product
  const compatibleProduct = outputProduct || lineProduct
  const availableDestinations = destinations.filter((item) => item.is_active && (
    !compatibleProduct || !item.oil_product || compatibleProduct === item.oil_product
  ))
  const nextForm = reconcileProcessingSelections(form, {
    source_id: fromExpander ? [] : availableSources, destination_id: availableDestinations,
  })
  if (nextForm !== form) {
    setForm(nextForm)
    if (chooseProduct) setChooseProduct(false)
  }
  const destination = availableDestinations.find((item) => String(item.id) === form.destination_id)
  const amount = Number(form.volume_liters)
  const canSubmit = (fromExpander || source) && destination && Number.isFinite(amount) && amount > 0 && (!viaFilter || filterName)
  const sourceVolume = Number(source?.current_volume_liters)
  const remaining = viaFilter ? 0 : sourceVolume - amount
  const finishingOutlet = viaFilter || fromExpander
  const canChooseProduct = (product) => (!lineProduct || lineProduct === product) && (!destination?.oil_product || destination.oil_product === product)

  function updateForm(field, value) {
    requestKey.current = null
    setSuccess(false)
    setForm((current) => ({ ...current, [field]: value }))
  }

  async function handleSubmit(event) {
    event.preventDefault()
    if (!canCreate || pending.current || !canSubmit) return
    if (!fromExpander && !outputProduct) {
      setChooseProduct(true)
      return
    }
    await submitMovement(outputProduct)
  }

  async function submitMovement(product) {
    if (!canCreate || pending.current || !canSubmit) return
    setChooseProduct(false)
    pending.current = true
    setIsSubmitting(true)
    try {
      const { source_id: sourceId, ...details } = form
      const payload = { ...details, ...(fromExpander ? {} : { source_id: sourceId, oil_product: product }) }
      const signature = JSON.stringify(payload)
      if (requestKey.current?.signature !== signature) requestKey.current = { signature, key: createIdempotencyKey() }
      const result = await submit({ ...payload, idempotency_key: requestKey.current.key })
      if (result) {
        setSuccess(true)
        setForm(emptyOilFinishingForm)
        requestKey.current = null
      }
    } finally {
      pending.current = false
      setIsSubmitting(false)
    }
  }

  return <DashboardShell title={t(config.title)} onLogout={onLogout} user={user}>
    <section className="page-title access-page-title">
      {!finishingOutlet && <p className="auth-eyebrow">{t('Переработка отработанного масла')}</p>}
      <h1>{t(config.title)}</h1>
      <p>{t(viaFilter ? 'В бак поступит указанный объём. Остаток песочного миксера обнулится полностью.'
        : fromExpander ? 'Укажите фактический объём слива. Солярка поступит в бак мимо фильтра.'
          : 'Движение по общей линии очистки. Солярка и веретенка проходят её по очереди, без смешивания.')}</p>
    </section>
    {error && <p className="access-error" role="alert">{t(error)}</p>}
    {canCreate && <section className="boiler-loading-layout">
      <article className="access-card">
        <h3>{t('Новое движение')}</h3>
        {viaFilter && (filterName
          ? <p>{t('Через фильтр')}: {t(filterName)}</p>
          : <p className="empty-state">{t('Настройте активный финишный фильтр.')}</p>)}
        <form className="crud-form" onSubmit={handleSubmit}>
          <fieldset className="oil-finishing-fields" disabled={isSubmitting}>
            {!fromExpander && <select aria-label={t('Источник')} required value={form.source_id} onChange={(event) => updateForm('source_id', event.target.value)}>
              <option value="">{t(fieldPrompts.source)}</option>
              {availableSources.map((item) => <option key={item.id} value={item.id}>{t(item.name)} · {volume(item.current_volume_liters)}</option>)}
            </select>}
            <select aria-label={t('Получатель')} required value={form.destination_id} onChange={(event) => updateForm('destination_id', event.target.value)}>
              <option value="">{t(fieldPrompts.destination)}</option>
              {availableDestinations.map((item) => <option key={item.id} value={item.id}>{t(item.name)} · {t('Свободно: ')}{volume(item.free_volume_liters)}</option>)}
            </select>
            <input
              aria-label={t('Объём движения, л')}
              placeholder={t('Объем')}
              required min="0.001" step="0.001" type="number"
              value={form.volume_liters} onChange={(event) => updateForm('volume_liters', event.target.value)}
            />
            {!fromExpander && !availableSources.length && <p className="empty-state">{t('Нет активных источников.')}</p>}
            {!availableDestinations.length && <p className="empty-state">{t('Нет подходящих активных получателей.')}</p>}
            <div className="form-actions"><button disabled={!canSubmit} type="submit">{isSubmitting ? t('Выполняется...') : t('Подтвердить движение')}</button></div>
          </fieldset>
        </form>
      </article>
      <aside className="boiler-loading-summary">
        <article className="access-card">
          <h3>{t('Предварительный баланс')}</h3>
          <p>{t('Продукт')}: {t(outputProduct === 'diesel' ? 'Солярка' : outputProduct === 'spindle' ? 'Веретенка' : 'Не выбран')}</p>
          {!fromExpander && <p>{t('Останется в источнике')}: {canSubmit ? volume(remaining) : '—'}</p>}
          <p>{t('Будет у получателя')}: {destination && canSubmit ? volume(Number(destination.current_volume_liters) + amount) : '—'}</p>
        </article>
      </aside>
    </section>}
    {success && <RecyclingSuccessModal onClose={() => setSuccess(false)} user={user} />}
    {chooseProduct && <Modal title={t('Выберите продукт исходного миксера.')} onClose={() => setChooseProduct(false)}>
      <p>{t('В учёте миксер пуст. Укажите, какой продукт фактически переливаете.')}</p>
      <div className="form-actions">
        <button type="button" disabled={!canChooseProduct('diesel')} onClick={() => submitMovement('diesel')}>{t('Солярка')}</button>
        <button type="button" disabled={!canChooseProduct('spindle')} onClick={() => submitMovement('spindle')}>{t('Веретенка')}</button>
      </div>
    </Modal>}
  </DashboardShell>
}
