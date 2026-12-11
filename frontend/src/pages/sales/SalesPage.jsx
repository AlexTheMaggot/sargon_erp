import { useEffect, useState } from 'react'
import { apiRequest } from '../../api/client'
import { DashboardShell } from '../../components/Layout/DashboardShell'
import { Modal } from '../../components/Modal/Modal'
import { emptySalesForms, salesModule, salesStages, salesTerms } from '../../constants/sales'
import { formatNumber, getLocale, t } from '../../i18n/core'
import { BuyerSearch } from './BuyerSearch.jsx'
import { SalesSearch } from './SalesSearch'
import './SalesPage.css'

const modes = { bulk: 'Розлив', packaged: 'В таре' }
const buyerTypes = [['company', 'Юр. Лицо'], ['contact', 'Физ. Лицо']]
const methodLabels = { bank: 'Перечисление', card: 'Карта', cash: 'Наличные' }
const paymentLabels = { deposit: 'Пополнение баланса', balance: 'Оплата с баланса', balance_return: 'Возврат на баланс', direct: 'Оплата', refund: 'Возврат оплаты' }
const createLabels = { contacts: 'Новый контакт', companies: 'Новая компания', products: 'Новый товар', deals: 'Новая сделка' }
const today = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Samarkand' }).format(new Date())
const number = (value) => formatNumber(value, { maximumFractionDigits: 3 })
const money = (value) => new Intl.NumberFormat(getLocale(), { style: 'currency', currency: 'UZS', currencyDisplay: 'code', maximumFractionDigits: 2 }).format(Number(value))
const dateLabel = (value) => value ? new Intl.DateTimeFormat(getLocale(), { timeZone: value.length === 10 ? 'UTC' : 'Asia/Samarkand' }).format(new Date(value)) : '—'
const options = (rows, display = (row) => row.name) => rows.map((row) => [row.id, display(row)])
const tankLabel = (tank) => [t(tank.name), tank.grade].filter(Boolean).join(' · ')
const idValue = (value) => value ? Number(value) : null

function SalesModal({ className, ...props }) {
  return <Modal {...props} className={['sales-dialog', className].filter(Boolean).join(' ')} manageFocus />
}

function requestId() {
  if (crypto.randomUUID) return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-')
}

function Field({ label, value = '', onChange, multiline, ...props }) {
  const common = { ...props, value, onChange: (event) => onChange(event.target.value) }
  return <label><span>{t(label)}</span>{multiline ? <textarea {...common} /> : <input {...common} />}</label>
}

function Choice({ label, value, onChange, choices, required = true }) {
  return <label><span>{t(label)}</span><select value={value ?? ''} onChange={(event) => onChange(event.target.value)} required={required}>
    <option value="">{t('Выберите из списка')}</option>
    {choices.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
  </select></label>
}

function MultiChoice({ label, values, onChange, choices }) {
  return <fieldset className="sales-multi"><legend>{t(label)}</legend>
    {choices.length === 0 && <p className="empty-state">{t('Нет доступных вариантов.')}</p>}
    {choices.map(([key, name]) => <label key={key}>
      <input type="checkbox" checked={values.includes(key)} onChange={(event) => onChange(event.target.checked ? [...values, key] : values.filter((value) => value !== key))} />
      <span>{name}</span>
    </label>)}
  </fieldset>
}

function Editor({ mode, record, data, close, run, busy, error, canUpdate }) {
  const initial = record || emptySalesForms[mode]
  const [form, setForm] = useState(initial)
  const buyerRequired = mode === 'deals' && !form.buyer_id
  const change = (field) => (value) => setForm((previous) => ({ ...previous, [field]: value }))
  const save = (event) => {
    event.preventDefault()
    if (buyerRequired) return
    const payload = mode === 'deals'
      ? { [form.buyer_type === 'company' ? 'company_id' : 'contact_id']: idValue(form.buyer_id), comment: form.comment }
      : { ...form }
    if (mode === 'products') payload.item_id = idValue(form.item_id)
    run(`${mode}/${record ? `${record.id}/` : ''}`, payload, record ? 'PATCH' : 'POST', close)
  }
  return <SalesModal onClose={busy ? undefined : close} title={t(record ? 'Редактировать' : createLabels[mode])}>
    <form className="crud-form" onSubmit={save}>
      {mode === 'contacts' && <>
        <Field label="ФИО" maxLength={180} onChange={change('full_name')} required value={form.full_name} />
        <Field label="Телефон" maxLength={50} onChange={change('phone')} required type="tel" value={form.phone} />
      </>}
      {mode === 'companies' && <>
        <Field label="Название" maxLength={180} onChange={change('name')} required value={form.name} />
        <Field label="Адрес" maxLength={300} onChange={change('address')} required value={form.address} />
        <Field label="ИНН" maxLength={32} onChange={change('tax_number')} value={form.tax_number} />
        <MultiChoice label="Контакты компании" values={form.contact_ids} onChange={change('contact_ids')} choices={options(data.contacts, (contact) => `${contact.full_name} · ${contact.phone}`)} />
      </>}
      {mode === 'products' && <>
        <Field label="Название" maxLength={120} onChange={change('name')} required value={form.name} />
        <Choice label="Вид продажи" value={form.kind} onChange={change('kind')} choices={Object.entries(modes).map(([code, label]) => [code, t(label)])} />
        <Field label="Цена, UZS" min="0" step="0.01" type="number" onChange={change('price')} required value={form.price} />
        {form.kind === 'bulk'
          ? <MultiChoice label="Подходящие баки" values={form.tank_ids} onChange={change('tank_ids')} choices={options(data.tanks, tankLabel)} />
          : <Choice label="Складская позиция" value={form.item_id} onChange={change('item_id')} choices={options(data.items)} />}
        <label className="sales-check"><input type="checkbox" checked={form.is_active} onChange={(event) => change('is_active')(event.target.checked)} />{t('Активен')}</label>
      </>}
      {mode === 'deals' && <>
        <fieldset className="sales-buyer">
          <legend>{t('Тип покупателя')}</legend>
          {buyerTypes.map(([type, label]) => <label key={type}>
            <input type="radio" name="sales-buyer-type" value={type} checked={form.buyer_type === type} disabled={busy}
              onChange={() => setForm((previous) => ({ ...previous, buyer_type: type, buyer_id: '' }))} />
            {t(label)}
          </label>)}
        </fieldset>
        <BuyerSearch key={form.buyer_type} buyerType={form.buyer_type} companies={data.companies} contacts={data.contacts}
          value={form.buyer_id} onChange={change('buyer_id')} disabled={busy} />
      </>}
      {['contacts', 'companies', 'deals'].includes(mode) && <Field label="Комментарий" multiline maxLength={2000} onChange={change('comment')} value={form.comment} />}
      {error && <p className="auth-error" role="alert">{t(error)}</p>}
      <div className="form-actions"><button type="submit" disabled={busy || buyerRequired || (record && !canUpdate)}>{t('Сохранить')}</button></div>
    </form>
  </SalesModal>
}

function PaymentHistory({ payments }) {
  return <ul className="sales-history">
    {payments.map((row) => <li key={row.id}><span>{dateLabel(row.payment_date)} · {t(paymentLabels[row.kind])} · {t(methodLabels[row.method])}{row.created_by && ` · ${row.created_by}`}</span><strong>{money(row.amount)}</strong></li>)}
  </ul>
}

function PaymentFields({ action, deal, submit, busy }) {
  const [form, setForm] = useState({ amount: '', payment_date: today(), method: 'cash', choice: 'direct', refund_of: '' })
  const [key] = useState(requestId)
  const change = (field) => (value) => setForm((previous) => ({ ...previous, [field]: value }))
  const refundChoices = (deal?.payments || []).filter((row) => row.kind === 'direct').map((row) => [row.id, `${dateLabel(row.payment_date)} · ${t(methodLabels[row.method])} · ${money(row.amount)}`])
  const paymentChoices = [
    ['cash', t('Наличные')], ['card', t('Карта')],
    deal?.company_id ? ['balance', t('С баланса клиента')] : ['bank', t('Перечисление')],
  ]
  return <form className="crud-form" onSubmit={(event) => {
    event.preventDefault()
    submit({ amount: form.amount, payment_date: form.payment_date, kind: action === 'refund' ? 'refund' : form.choice, method: form.method, refund_of: idValue(form.refund_of), request_id: key })
  }}>
    {action === 'payment' && <>
      <Choice label="Способ оплаты" value={form.choice === 'balance' ? 'balance' : form.method} onChange={(value) => setForm({ ...form, choice: value === 'balance' ? 'balance' : 'direct', method: value })} choices={paymentChoices} />
    </>}
    {action === 'refund' && <Choice label="Возвращаемый платёж" value={form.refund_of} onChange={change('refund_of')} choices={refundChoices} />}
    <Field label="Сумма, UZS" min="0.01" step="0.01" type="number" value={form.amount} onChange={change('amount')} required />
    <Field label={action === 'refund' ? 'Дата возврата' : 'Дата оплаты'} type="date" max={today()} value={form.payment_date} onChange={change('payment_date')} required />
    <div className="form-actions"><button type="submit" disabled={busy}>{t(action === 'deposit' ? 'Пополнить баланс' : action === 'refund' ? 'Записать возврат' : 'Записать оплату')}</button></div>
  </form>
}

function DealMetrics({ deal }) {
  return <div className="sales-fields sales-metrics">
    <div><span>{t('Сумма сделки')}</span><strong>{money(deal.total)}</strong></div>
    <div><span>{t('Оплачено')}</span><strong>{money(deal.paid)}</strong></div>
    <div><span>{t(deal.status === 'shipped' ? 'Долг по сделке' : 'К оплате')}</span><strong>{money(deal.status === 'shipped' ? deal.debt : deal.remaining)}</strong></div>
    {Number(deal.overpayment) > 0 && <div><span>{t('Переплата')}</span><strong>{money(deal.overpayment)}</strong></div>}
  </div>
}

function DealEdit({ deal, products, run, saved, busy }) {
  const [form, setForm] = useState(deal)
  const change = (field) => (value) => setForm((previous) => ({ ...previous, [field]: value }))
  const updateLine = (index, fields) => setForm((previous) => ({ ...previous, lines: previous.lines.map((line, position) => position === index ? { ...line, ...fields } : line) }))
  const choices = products.filter((product) => product.is_active).map((product) => ({ id: product.id, title: product.name }))
  const missingProduct = form.lines.some((line) => !line.product_id || line.productSearchPending)
  return <form className="crud-form sales-deal-edit" onSubmit={(event) => {
    event.preventDefault()
    if (missingProduct) return
    run(`deals/${deal.id}/`, { ...form, lines: form.lines.map(({ id, product_id, quantity, price }) => ({ id, product_id, quantity, price })) }, 'PATCH', saved)
  }}>
    <div className="sales-deal-fields">
      <DealMetrics deal={deal} />
      <div className="sales-fields">
        <Choice label="Условия оплаты" value={form.terms} onChange={change('terms')} choices={salesTerms.map(([code, label]) => [code, t(label)])} required={false} />
        <Field label="Плановая дата отгрузки" type="date" value={form.planned_date} onChange={change('planned_date')} />
        {form.terms === 'mixed' && <Field label="Предоплата, %" type="number" min="0.01" max="99.99" step="0.01" value={form.advance_percent} onChange={change('advance_percent')} required />}
      </div>
      <Field label="Комментарий" multiline maxLength={2000} value={form.comment} onChange={change('comment')} />
    </div>
    <section className="sales-lines sales-products-panel" aria-labelledby="deal-products-title">
      <header className="sales-products-header">
        <h4 id="deal-products-title">{t('Товары')}</h4>
        <button type="button" className="secondary-button" onClick={() => change('lines')([...form.lines, { key: requestId(), product_id: '', quantity: '', price: '' }])}>{t('Добавить товар')}</button>
      </header>
      {form.lines.map((line, index) => {
        const product = products.find((row) => row.id === Number(line.product_id))
        const step = product?.kind === 'packaged' ? '1' : '0.001'
        return <div className="sales-line" key={line.key || line.id}>
          <SalesSearch label="Товар" placeholder="Поиск по названию товара" noResults="Товары не найдены."
            disabled={busy} value={line.productSearchPending ? '' : line.product_id}
            options={product && !product.is_active ? [...choices, { id: product.id, title: product.name }] : choices}
            onChange={(value) => {
              if (!value || value === line.product_id) {
                updateLine(index, { productSearchPending: !value })
                return
              }
              const selection = products.find((row) => row.id === value)
              updateLine(index, { id: null, product_id: value, price: selection.price, key: line.key || line.id, productSearchPending: false })
            }} />
          <Field label={product?.kind === 'packaged' ? 'Количество, шт.' : 'Количество, л'} min={step} step={step} type="number" value={line.quantity} onChange={(value) => updateLine(index, { quantity: value })} required />
          <Field label="Цена, UZS" min="0" step="0.01" type="number" value={line.price} onChange={(value) => updateLine(index, { price: value })} required />
          <button type="button" className="secondary-button" onClick={() => change('lines')(form.lines.filter((_, position) => position !== index))}>{t('Убрать строку')}</button>
        </div>
      })}
    </section>
    <div className="form-actions sales-deal-edit-actions">
      <button type="submit" disabled={busy || missingProduct}>{t('Сохранить')}</button>
    </div>
  </form>
}

function ShippingForm({ deal, data, submit, busy }) {
  const [date, setDate] = useState(today)
  const [sources, setSources] = useState({})
  return <form className="crud-form" onSubmit={(event) => {
    event.preventDefault()
    submit({ revision: deal.revision, shipment_date: date, sources: Object.fromEntries(Object.entries(sources).map(([key, value]) => [key, Number(value)])) })
  }}>
    <Field label="Фактическая дата отгрузки" type="date" max={today()} value={date} onChange={setDate} required />
    {deal.lines.map((line) => {
      const product = data.products.find((row) => row.id === line.product_id)
      const choices = line.kind === 'bulk' ? options(data.tanks.filter((tank) => product?.tank_ids.includes(tank.id)), tankLabel) : options(data.warehouses)
      return <div key={line.id}><p>{line.product_name} · {number(line.quantity)} {t(line.kind === 'bulk' ? 'л' : 'шт.')}</p>
        <Choice label={line.kind === 'bulk' ? 'Бак' : 'Склад'} value={sources[line.id]} onChange={(value) => setSources({ ...sources, [line.id]: value })} choices={choices} /></div>
    })}
    <div className="form-actions"><button type="submit" disabled={busy}>{t('Провести отгрузку')}</button></div>
  </form>
}

function DealDetails({ deal, data, run, busy, error, clearError, close, canUpdate }) {
  const [action, setAction] = useState('')
  const choose = (nextAction) => { clearError(); setAction(nextAction) }
  const saved = () => setAction('')
  const editing = action === 'edit'
  const locked = ['shipped', 'cancelled'].includes(deal.status)
  const request = (path, body) => run(`deals/${deal.id}/${path}/`, body, 'POST', saved)
  return <SalesModal className={editing ? 'sales-deal-editor' : undefined} onClose={busy ? undefined : close} title={`${t('Сделка')} №${deal.id} · ${deal.customer_name}`}>
    {editing ? <DealEdit key={deal.revision} deal={deal} products={data.products} run={run} saved={saved} busy={busy} /> : <div className="crud-form">
      <DealMetrics deal={deal} />
      {deal.planned_date && <div>{t('Плановая дата отгрузки')}: {dateLabel(deal.planned_date)}</div>}
      {deal.shipment_date && <div>{t('Фактическая дата отгрузки')}: {dateLabel(deal.shipment_date)}</div>}
      {deal.terms && <div>{t('Условия оплаты')}: {t(salesTerms.find(([code]) => code === deal.terms)?.[1])}{deal.terms === 'mixed' && ` · ${t('Предоплата')} ${number(deal.advance_percent)}%`}</div>}
      {deal.comment && <p>{deal.comment}</p>}
      <ul className="sales-history">{deal.lines.map((line) => <li key={line.id}>
        <span>{line.product_name} · {number(line.quantity)} {t(line.kind === 'bulk' ? 'л' : 'шт.')}</span><strong>{money(line.total)}</strong>
      </li>)}</ul>
      {!action && canUpdate && <div className="form-actions">
        {!locked && <button type="button" onClick={() => choose('edit')}>{t('Редактировать')}</button>}
        {deal.status === 'confirmed' && <button type="button" onClick={() => choose('ship')}>{t('Отгрузить')}</button>}
        {deal.status !== 'cancelled' && Number(deal.remaining) > 0 && <button type="button" onClick={() => choose('payment')}>{t('Оплата')}</button>}
        {Number(deal.overpayment) > 0 && <button type="button" onClick={() => choose('refund')}>{t('Возврат оплаты')}</button>}
        {!locked && <button className="danger-button" type="button" onClick={() => choose('cancel')}>{t('Отменить сделку')}</button>}
      </div>}
    </div>}
    {action === 'ship' && <ShippingForm deal={deal} data={data} submit={(body) => request('ship', body)} busy={busy} />}
    {['payment', 'refund'].includes(action) && <PaymentFields key={action} action={action} deal={deal} submit={(body) => request('payments', body)} busy={busy} />}
    {action === 'cancel' && <div className="confirm-modal-body">
      <p>{t(deal.company_id ? 'Отменить сделку до отгрузки? Средства, списанные с баланса, вернутся на баланс клиента.' : 'Отменить сделку до отгрузки?')}</p>
      <button className="danger-button" type="button" disabled={busy} onClick={() => request('cancel', { revision: deal.revision })}>{t('Подтвердить отмену')}</button>
    </div>}
    {action && <button className="secondary-button" type="button" disabled={busy} onClick={() => choose('')}>{t('Назад')}</button>}
    {error && <p className="auth-error" role="alert">{t(error)}</p>}
    {deal.payments.length > 0 && <section><h4>{t('История оплат')}</h4><PaymentHistory payments={deal.payments} /></section>}
  </SalesModal>
}

function CompanyBalance({ record, token, run, busy, error, close, canUpdate }) {
  const [history, setHistory] = useState(null)
  const [loadError, setLoadError] = useState('')
  const [depositVersion, setDepositVersion] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    apiRequest(`/api/sales/companies/${record.id}/payments/`, token, { signal: controller.signal })
      .then(setHistory).catch((failure) => { if (!controller.signal.aborted) setLoadError(failure.message) })
    return () => controller.abort()
  }, [record.id, record.balance, depositVersion, token])
  return <SalesModal onClose={busy ? undefined : close} title={`${t('Баланс клиента')} · ${record.name}`}>
    <p><strong>{money(history?.balance ?? record.balance)}</strong></p>
    {canUpdate && <PaymentFields key={depositVersion} action="deposit" submit={(body) => run(`companies/${record.id}/payments/`, body, 'POST', () => setDepositVersion((version) => version + 1))} busy={busy} />}
    {(error || loadError) && <p className="auth-error" role="alert">{t(error || loadError)}</p>}
    {history && <PaymentHistory payments={history.payments} />}
  </SalesModal>
}

function Board({ deals, open }) {
  return <section className="sales-board" aria-label={t('Канбан сделок')}>
    {salesStages.map(([stage, title]) => {
      const cards = deals.filter((deal) => deal.status === stage)
      return <div className={`sales-column sales-column-${stage}`} key={stage}>
        <header><h2>{t(title)}</h2><span>{cards.length}</span></header>
        {cards.map((deal) => <button className="sales-card" key={deal.id} type="button" onClick={() => open(deal.id)}>
          <span>№{deal.id} · {t(deal.company_id ? 'Юр. Лицо' : 'Физ. Лицо')}</span><strong>{deal.customer_name}</strong>
          <span>{money(deal.total)}</span>
          {deal.shipment_date || deal.planned_date ? <span>{dateLabel(deal.shipment_date || deal.planned_date)}</span> : null}
          {Number(deal.debt) > 0 && <span>{t('Долг по сделке')}: {money(deal.debt)}</span>}
        </button>)}
        {!cards.length && <p className="empty-state">{t('Нет сделок')}</p>}
      </div>
    })}
  </section>
}

export function SalesPage({ onLogout, page, token, user }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [loadError, setLoadError] = useState('')
  const [busy, setBusy] = useState(false)
  const [modal, setModal] = useState(null)
  const { section, label } = page
  const can = (permission) => user?.is_admin || user?.access?.[salesModule]?.includes(permission)

  async function load() {
    const refreshed = await apiRequest('/api/sales/', token)
    setData(refreshed)
    setLoadError('')
  }
  useEffect(() => {
    const controller = new AbortController()
    apiRequest('/api/sales/', token, { signal: controller.signal })
      .then(setData).catch((failure) => { if (!controller.signal.aborted) setLoadError(failure.message) })
    return () => controller.abort()
  }, [token])

  function open(next) {
    setError('')
    setModal(next)
  }

  async function run(path, body, method, after) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const result = await apiRequest(`/api/sales/${path}`, token, { method, body: JSON.stringify(body) })
      after(result)
      await load().catch((failure) => setLoadError(failure.message))
    } catch (failure) {
      setError(failure.message)
    } finally {
      setBusy(false)
    }
  }

  const record = data && modal?.id && data[section]?.find((row) => row.id === modal.id)
  const close = () => open(null)
  return <DashboardShell title={t(label)} user={user} onLogout={onLogout}>
    <section className="sales-page">
      <header className="page-title sales-heading"><h1>{t(label)}</h1><div className="form-actions">
        {data && can('create') && <button type="button" onClick={() => open({ mode: 'edit' })}>{t(createLabels[section])}</button>}
      </div></header>
      {loadError && <p className="auth-error" role="alert">{t(loadError)}</p>}
      {!data && !loadError && <p className="empty-state">{t('Загрузка…')}</p>}
      {data && section === 'deals' && <Board deals={data.deals} open={(id) => open({ mode: 'deal', id })} />}
      {data && section !== 'deals' && <div className="sales-directory">
        {data[section].map((row) => <article className="sales-record" key={row.id}>
          <div>
            <strong>{row.name || row.full_name}</strong>
            {section === 'contacts' && <p>{row.phone}</p>}
            {section === 'companies' && <><p>{row.address}</p><p>{t('Баланс клиента')}: {money(row.balance)}</p></>}
            {section === 'products' && <p>{t(modes[row.kind])} · {money(row.price)} / {t(row.kind === 'bulk' ? 'л' : 'шт.')}{!row.is_active && ` · ${t('Неактивен')}`}</p>}
          </div>
          <div className="form-actions">
            {section === 'companies' && <button type="button" onClick={() => open({ mode: 'balance', id: row.id })}>{t('Баланс клиента')}</button>}
            {can('update') && <button className="secondary-button" type="button" onClick={() => open({ mode: 'edit', id: row.id })}>{t('Редактировать')}</button>}
          </div>
        </article>)}
        {!data[section].length && <p className="empty-state">{t('Нет записей')}</p>}
      </div>}
    </section>
    {modal?.mode === 'edit' && <Editor mode={section} record={record} data={data} close={close} run={(path, body, method, after) => run(path, body, method, section === 'deals' ? (result) => open({ mode: 'deal', id: result.id }) : after)} busy={busy} error={error} canUpdate={can('update')} />}
    {modal?.mode === 'deal' && record && <DealDetails deal={record} data={data} run={run} busy={busy} error={error} clearError={() => setError('')} close={close} canUpdate={can('update')} />}
    {modal?.mode === 'balance' && record && <CompanyBalance record={record} token={token} run={run} busy={busy} error={error} close={close} canUpdate={can('update')} />}
  </DashboardShell>
}
