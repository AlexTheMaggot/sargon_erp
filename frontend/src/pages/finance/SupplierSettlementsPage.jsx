import { useEffect, useRef, useState } from 'react'
import { apiRequest } from '../../api/client'
import { DashboardShell } from '../../components/Layout/DashboardShell'
import { Modal } from '../../components/Modal/Modal'
import { SearchableSupplierSelect } from '../../components/SupplierSearch/SearchableSupplierSelect'
import { settlementPeriods, settlementsModule, settlementsTitle, supplierPaymentMethods } from '../../constants/supplierSettlements'
import { formatNumber, getLocale, t } from '../../i18n/core'
import './SupplierSettlementsPage.css'

const endpoint = '/api/supplier-settlements/'
const emptyRange = { from: '', to: '' }
const batchStates = { pending: 'Ожидает приёмки', received: 'Принята', rejected: 'Отклонена' }

function money(value, digits = 2) {
  if (value == null) return '—'
  if (typeof value === 'number') return formatNumber(value, { maximumFractionDigits: digits })
  const [integer, fractional = ''] = value.split('.')
  const decimal = fractional.slice(0, digits).replace(/0+$/, '')
  const group = new Intl.NumberFormat(getLocale())
  const separator = decimal ? group.formatToParts(1.1).find((part) => part.type === 'decimal').value : ''
  return group.format(BigInt(integer)) + separator + decimal
}

function quantity(value) {
  return value == null ? '—' : formatNumber(value, { maximumFractionDigits: 7 })
}

function displayDate(value) {
  if (!value) return '—'
  const date = new Date(value)
  return new Intl.DateTimeFormat(getLocale(), value.length === 10 ? { timeZone: 'UTC' } : {}).format(date)
}

function batchLabel(batch) {
  return batch ? t`Приём №${batch.receipt_id} · партия №${batch.number}` : '—'
}

function reportRange(period, today, customRange) {
  if (period === 'custom') return customRange
  if (period === 'all' || !today) return emptyRange
  const start = new Date(`${today}T00:00:00Z`)
  if (period.startsWith('last')) start.setUTCDate(start.getUTCDate() - Number(period.slice(4)) + 1)
  if (period === 'week') start.setUTCDate(start.getUTCDate() - (start.getUTCDay() + 6) % 7)
  if (period === 'month') start.setUTCDate(1)
  if (period === 'quarter') start.setUTCMonth(Math.floor(start.getUTCMonth() / 3) * 3, 1)
  return { from: start.toISOString().slice(0, 10), to: today }
}

function Balance({ balance }) {
  return (
    <section className="settlement-metrics" aria-label={t('Баланс поставщика')}>
      {[
        ['Долг поставщику, сум', balance.debt],
        ['Свободный аванс, сум', balance.free_advance],
        ['Аванс за выбранные партии, сум', balance.reserved_advance],
      ].map(([label, value]) => (
        <article key={label} className="access-card">
          <span>{t(label)}</span>
          <strong>{money(value)}</strong>
        </article>
      ))}
    </section>
  )
}

function BatchList({ items, canWrite, onCost }) {
  return <article className="access-card settlement-panel">
    <h2>{t('Партии отработки')}</h2>
    {!items.length ? <p className="empty-state">{t('Нет партий этого поставщика.')}</p> : (
      <div className="settlement-table" tabIndex={0} role="region" aria-label={t('Партии отработки')}>
        <table>
          <thead><tr>{['Партия', 'Дата приёмки', 'Количество, л', 'Масса, кг', 'Стоимость, сум', 'Сум/л', 'Сум/кг', 'Оплачено', 'Долг', 'Статус'].map((label) => <th scope="col" key={label}>{t(label)}</th>)}{canWrite && <th scope="col">{t('Действия')}</th>}</tr></thead>
          <tbody>{items.map((batch) => (
            <tr key={batch.id}>
              <th scope="row">{batchLabel(batch)}</th>
              <td>{displayDate(batch.received_at)}</td>
              <td>{quantity(batch.quantity_liters)}</td>
              <td>{quantity(batch.quantity_kg)}</td>
              <td>{money(batch.total_amount)}</td>
              <td>{money(batch.price_per_liter, 4)}</td>
              <td>{money(batch.price_per_kg, 4)}</td>
              <td>{money(batch.paid_amount)}</td>
              <td>{money(batch.debt)}</td>
              <td>{t(batch.state === 'received' && batch.total_amount === null ? 'Стоимость не указана' : batchStates[batch.state])}</td>
              {canWrite && <td>{batch.state === 'received' && (batch.cost_locked
                ? <small>{t('Стоимость зафиксирована')}</small>
                : <button type="button" className="secondary-button" onClick={() => onCost(batch)}>{t('Указать стоимость')}</button>)}</td>}
            </tr>
          ))}</tbody>
        </table>
      </div>
    )}
  </article>
}

function PaymentList({ payments, batches, canWrite, onCancel }) {
  const batchById = new Map(batches.map((batch) => [batch.id, batch]))
  return <article className="access-card settlement-panel">
    <h2>{t('История оплат')}</h2>
    {!payments.length && <p className="empty-state">{t('Оплат поставщику ещё нет.')}</p>}
    {payments.map((payment) => (
      <details key={payment.id} className="settlement-payment">
        <summary>
          <strong>{displayDate(payment.payment_date)} · {money(payment.amount)} {t('сум')}</strong>
          <span>{t(supplierPaymentMethods[payment.method])}{payment.cancellation ? ` · ${t('Оплата отменена')}` : ''}</span>
        </summary>
        <div className="settlement-payment-detail">
          {payment.created_by && <p>{t('Сотрудник')}: {payment.created_by}</p>}
          <p>{t('Назначение оплаты')}: {payment.target_ids.length ? payment.target_ids.map((id) => batchLabel(batchById.get(id))).join('; ') : t('По очереди задолженности')}</p>
          {payment.allocations.length > 0 && <>
            <strong>{t('Зачёты по оплате')}</strong>
            <ul>{payment.allocations.map((allocation, index) => (
              <li key={`${allocation.batch_id}-${index}`}>{batchLabel(batchById.get(allocation.batch_id))} · {money(allocation.amount)} {t('сум')} · {t(allocation.timing === 'prepayment' ? 'Предоплата' : 'Постоплата')}</li>
            ))}</ul>
          </>}
          {Number(payment.reserved_advance) > 0 && <p>{t('Аванс за выбранные партии, сум')}: {money(payment.reserved_advance)}</p>}
          {Number(payment.free_advance) > 0 && <p>{t('Свободный аванс, сум')}: {money(payment.free_advance)}</p>}
          {payment.cancellation
            ? <p>{t('Причина отмены')}: {payment.cancellation.reason} · {displayDate(payment.cancellation.created_at)}{payment.cancellation.created_by && ` · ${payment.cancellation.created_by}`}</p>
            : canWrite && <button type="button" className="secondary-button" onClick={() => onCancel(payment)}>{t('Отменить оплату')}</button>}
        </div>
      </details>
    ))}
  </article>
}

function SettlementDialog({ entry, batches, today, busy, error, onChange, onSubmit, onClose }) {
  const { type, form, batch } = entry
  const title = { cost: 'Стоимость партии', payment: 'Записать оплату', cancel: 'Отменить оплату' }[type]
  const availableBatches = batches.filter((item) => item.state !== 'rejected' && (item.total_amount === null || Number(item.debt) > 0))
  const set = (key, value) => onChange({ ...form, [key]: value })

  return (
    <Modal title={t(title)} onClose={busy ? undefined : onClose} className="settlement-dialog" manageFocus>
      <form className="crud-form" onSubmit={onSubmit}>
        <fieldset className="settlement-fields" disabled={busy}>
          {type === 'cost' && <>
            <p>{batchLabel(batch)} · {quantity(batch.quantity_liters)} {t('л')} · {quantity(batch.quantity_kg)} {t('кг')}</p>
            <label>{t('Общая стоимость партии, сум')}<input type="number" min="0" step="0.01" required value={form.total_amount} onChange={(event) => set('total_amount', event.target.value)} /></label>
            {form.total_amount !== '' && Number.isFinite(Number(form.total_amount)) && Number(batch.quantity_kg) > 0 && (
              <p>{money(Number(form.total_amount) / Number(batch.quantity_kg), 4)} {t('Сум/кг')} · {money(Number(form.total_amount) / Number(batch.quantity_liters), 4)} {t('Сум/л')}</p>
            )}
          </>}
          {type === 'payment' && <>
            <label>{t('Сумма, сум')}<input type="number" min="0.01" step="0.01" required value={form.amount} onChange={(event) => set('amount', event.target.value)} /></label>
            <label>{t('Дата оплаты')}<input type="date" required max={today} value={form.payment_date} onChange={(event) => set('payment_date', event.target.value)} /></label>
            <label>{t('Способ оплаты')}<select required value={form.method} onChange={(event) => set('method', event.target.value)}>
              {Object.entries(supplierPaymentMethods).map(([value, label]) => <option value={value} key={value}>{t(label)}</option>)}
            </select></label>
            <div className="settlement-targets">
              <strong>{t('Партии для предоплаты')}</strong>
              <p>{t('Если не выбрать партии, оплата автоматически закроет самые старые долги. Остаток сохранится как свободный аванс.')}</p>
              {availableBatches.map((item) => (
                <label key={item.id}>
                  <input type="checkbox" checked={form.batch_ids.includes(item.id)} onChange={(event) => set('batch_ids',
                    event.target.checked ? [...form.batch_ids, item.id] : form.batch_ids.filter((id) => id !== item.id))} />
                  <span>{batchLabel(item)} · {displayDate(item.received_at || item.receipt_created_at)} · {item.total_amount === null ? t('Стоимость не указана') : `${money(item.debt)} ${t('сум')}`}</span>
                </label>
              ))}
            </div>
          </>}
          {type === 'cancel' && <>
            <p>{t('Запись останется в истории. Система пересчитает долг и аванс поставщика.')}</p>
            <p>{displayDate(entry.payment.payment_date)} · {money(entry.payment.amount)} {t('сум')}</p>
            <label>{t('Причина отмены')}<textarea required maxLength={500} rows={3} value={form.reason} onChange={(event) => set('reason', event.target.value)} /></label>
          </>}
          {error && <p className="access-error" role="alert">{t(error)}</p>}
          <div className="form-actions">
            <button type="submit" className={type === 'cancel' ? 'danger-button' : undefined}>{t(type === 'cancel' ? 'Подтвердить отмену' : 'Сохранить')}</button>
            <button type="button" className="secondary-button" onClick={onClose}>{t('Отмена')}</button>
          </div>
        </fieldset>
      </form>
    </Modal>
  )
}

export default function SupplierSettlementsPage({ onLogout, token, user }) {
  const [suppliers, setSuppliers] = useState([])
  const [today, setToday] = useState('')
  const [supplierId, setSupplierId] = useState('')
  const [period, setPeriod] = useState('all')
  const [customRange, setCustomRange] = useState(emptyRange)
  const [revision, setRevision] = useState(0)
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [dialog, setDialog] = useState(null)
  const [dialogError, setDialogError] = useState('')
  const [busy, setBusy] = useState(false)
  const submitting = useRef(false)
  const canWrite = user?.is_admin || user?.access?.[settlementsModule]?.includes('create')
  const { from, to } = reportRange(period, today, customRange)
  const invalidRange = from && to && from > to
  const supplierUrl = supplierId ? `${endpoint}${supplierId}/` : ''
  const current = data?.supplier.id === Number(supplierId) ? data : null

  useEffect(() => {
    const controller = new AbortController()
    apiRequest(endpoint, token, { signal: controller.signal }).then((result) => {
      if (controller.signal.aborted) return
      setSuppliers(result.items)
      setToday(result.today)
    }).catch((failure) => {
      if (!controller.signal.aborted) setError(failure.message)
    })
    return () => controller.abort()
  }, [token])

  useEffect(() => {
    if (!supplierUrl) return undefined
    const controller = new AbortController()
    const query = new URLSearchParams(invalidRange ? {} : { date_from: from, date_to: to })
    apiRequest(`${supplierUrl}?${query}`, token, { signal: controller.signal }).then((result) => {
      if (controller.signal.aborted) return
      setError('')
      setData({ ...result, reportFrom: from, reportTo: to })
    }).catch((failure) => {
      if (!controller.signal.aborted) setError(failure.message)
    })
    return () => controller.abort()
  }, [supplierUrl, token, from, to, invalidRange, revision])

  function openDialog(entry) {
    setDialogError('')
    setDialog(entry)
  }

  function openPayment() {
    const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16))
    const requestId = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
    openDialog({ type: 'payment', form: { amount: '', payment_date: today, method: 'bank_transfer', batch_ids: [], request_id: requestId } })
  }

  async function submit(event) {
    event.preventDefault()
    if (!canWrite || !dialog || submitting.current) return
    submitting.current = true
    setBusy(true)
    setDialogError('')
    const action = {
      cost: `batches/${dialog.batch?.id}/cost/`,
      payment: 'payments/',
      cancel: `payments/${dialog.payment?.id}/cancel/`,
    }[dialog.type]
    try {
      await apiRequest(supplierUrl + action, token, { method: 'POST', body: JSON.stringify(dialog.form) })
      setDialog(null)
      setData(null)
      setRevision((value) => value + 1)
    } catch (failure) {
      setDialogError(failure.message)
    } finally {
      submitting.current = false
      setBusy(false)
    }
  }

  return <DashboardShell title={t(settlementsTitle)} onLogout={onLogout} user={user}>
    <div className="settlement-page">
      <header className="page-title settlement-heading">
        <h1>{t(settlementsTitle)}</h1>
        {current && canWrite && <button type="button" onClick={openPayment}>{t('Записать оплату')}</button>}
      </header>
      <section className="access-card">
        <div className="settlement-select">
          <SearchableSupplierSelect
            resetSelectionOnInput
            suppliers={suppliers}
            value={supplierId}
            onChange={(value) => {
              setError('')
              setData(null)
              setSupplierId(value)
            }}
          />
        </div>
      </section>
      {error && <p className="access-error" role="alert">{t(error)}</p>}
      {supplierId && !current && !error && <p className="empty-state">{t('Загрузка…')}</p>}
      {current && <>
        <Balance balance={current.balance} />
        <article className="access-card settlement-panel">
          <h2>{t('Отчёт по отработке')}</h2>
          <div className="settlement-filters">
            <label>{t('Период')}<select value={period} onChange={(event) => setPeriod(event.target.value)}>
              {Object.entries(settlementPeriods).map(([value, label]) => <option key={value} value={value}>{t(label)}</option>)}
            </select></label>
            {period === 'custom' && <>
              <label>{t('Дата с')}<input type="date" value={customRange.from} onChange={(event) => setCustomRange({ ...customRange, from: event.target.value })} /></label>
              <label>{t('Дата по')}<input type="date" value={customRange.to} onChange={(event) => setCustomRange({ ...customRange, to: event.target.value })} /></label>
            </>}
          </div>
          {invalidRange ? <p className="access-error">{t('Дата окончания не может быть раньше даты начала.')}</p>
            : (current.reportFrom !== from || current.reportTo !== to) ? <p className="empty-state">{t('Загрузка…')}</p> : <>
            <div className="settlement-report">
              <span>{t('Принято партий')}: <strong>{current.report.received_count}</strong></span>
              <span>{t('Принято, л')}: <strong>{quantity(current.report.received_liters)}</strong></span>
              <span>{t('Стоимость принятого сырья, сум')}: <strong>{money(current.report.incomplete && current.report.received_count === current.report.missing_cost_count ? null : current.report.known_cost)}</strong></span>
              <span>{t('Оплачено поставщику, сум')}: <strong>{money(current.report.paid_amount)}</strong></span>
            </div>
            {current.report.incomplete && <p className="settlement-incomplete"><strong>{t('Расчёт неполный')}</strong> · {t`Партий без стоимости: ${current.report.missing_cost_count}`}</p>}
          </>}
        </article>
        <BatchList items={current.batches} canWrite={canWrite} onCost={(batch) => openDialog({ type: 'cost', batch, form: { total_amount: batch.total_amount ?? '' } })} />
        <PaymentList payments={current.payments} batches={current.batches} canWrite={canWrite} onCancel={(payment) => openDialog({ type: 'cancel', payment, form: { reason: '' } })} />
      </>}
      {dialog && current && <SettlementDialog entry={dialog} batches={current.batches} today={today} busy={busy} error={dialogError}
        onChange={(form) => setDialog((entry) => ({ ...entry, form }))} onSubmit={submit} onClose={() => setDialog(null)} />}
    </div>
  </DashboardShell>
}
