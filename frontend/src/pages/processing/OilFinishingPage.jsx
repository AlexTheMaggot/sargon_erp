import { useRef, useState } from 'react'
import { DashboardShell } from '../../components/Layout/DashboardShell'
import { Modal } from '../../components/Modal/Modal'
import { BalanceWarningModal } from '../../components/Modal/BalanceWarningModal'
import { oilFinishingForms } from '../../constants/oilFinishing'
import { emptyOilFinishingForm } from '../../constants/forms'
import { useOilFinishing } from '../../hooks/useOilFinishing'
import { formatNumber, t } from '../../i18n/core'
import './OilFinishingPage.css'

function volume(value) {
  return `${formatNumber(value, { maximumFractionDigits: 3 })} ${t('л')}`
}

export function OilFinishingPage({ onLogout, step, token, user }) {
  const config = oilFinishingForms[step]
  const { fromExpander, fieldPrompts, viaFilter } = config
  const [form, setForm] = useState(emptyOilFinishingForm)
  const [success, setSuccess] = useState(null)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [chooseProduct, setChooseProduct] = useState(false)
  const pending = useRef(false)
  const requestKey = useRef(null)
  const { sources, destinations, filterName, lineProduct, error, submit, balanceConfirmation } = useOilFinishing(token, step)
  const canCreate = user?.is_admin || user?.access?.[step]?.includes('create')
  const availableSources = sources.filter((item) => item.is_active)
  const source = availableSources.find((item) => String(item.id) === form.source_id)
  const outputProduct = fromExpander ? 'diesel' : source?.oil_product
  const availableDestinations = destinations.filter((item) => item.is_active && (
    !outputProduct || !item.oil_product || outputProduct === item.oil_product
  ))
  const destination = availableDestinations.find((item) => String(item.id) === form.destination_id)
  const amount = Number(form.volume_liters)
  const exceedsSource = source && amount > Number(source.current_volume_liters)
  const exceedsDestination = destination && amount > Number(destination.free_volume_liters)
  const otherProductOnLine = source?.oil_product && lineProduct && source.oil_product !== lineProduct
  const canSubmit = (fromExpander || source) && destination && Number.isFinite(amount) && amount > 0 && !otherProductOnLine && (!viaFilter || filterName)
  const sourceVolume = Number(source?.current_volume_liters)
  const remaining = viaFilter ? 0 : sourceVolume - amount
  const finishingOutlet = viaFilter || fromExpander

  function updateForm(field, value) {
    requestKey.current = null
    setSuccess(null)
    setForm((current) => ({ ...current, [field]: value, ...(field === 'source_id' ? { destination_id: '' } : {}) }))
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
    requestKey.current ||= globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`
    try {
      const { source_id: sourceId, ...details } = form
      const result = await submit({
        ...details, ...(fromExpander ? {} : { source_id: sourceId, oil_product: product }), idempotency_key: requestKey.current,
      })
      if (result) {
        setSuccess(result)
        setForm(emptyOilFinishingForm)
        requestKey.current = null
      }
    } finally {
      pending.current = false
      setIsSubmitting(false)
    }
  }

  const successCard = success && <article className="access-card movement-success-card" role="status">
    <h3>{t('Движение выполнено')}: {success.movement_number}</h3>
    <span>{t(success.source)} → {t(success.destination)} · {t(success.product_name)} · {volume(success.volume_liters)}</span>
  </article>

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
            {exceedsSource && <p className="access-error">{t('В источнике недостаточно продукта.')}</p>}
            {exceedsDestination && <p className="access-error">{t('Объём превышает свободную вместимость получателя.')}</p>}
            {otherProductOnLine && <p className="access-error">{t('Общая линия занята другим продуктом. Сначала полностью освободите линию.')}</p>}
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
        {finishingOutlet && successCard}
      </aside>
    </section>}
    {!finishingOutlet && success && <section className="access-grid">{successCard}</section>}
    {chooseProduct && <Modal title={t('Выберите продукт исходного миксера.')} onClose={() => setChooseProduct(false)}>
      <p>{t('В учёте миксер пуст. Укажите, какой продукт фактически переливаете.')}</p>
      <div className="form-actions">
        <button type="button" onClick={() => submitMovement('diesel')}>{t('Солярка')}</button>
        <button type="button" onClick={() => submitMovement('spindle')}>{t('Веретенка')}</button>
      </div>
    </Modal>}
    <BalanceWarningModal confirmation={balanceConfirmation} />
  </DashboardShell>
}
