import { ListControls } from '../../components/ListControls/ListControls'
import { useListControls } from '../../hooks/useListControls'
import { t } from '../../i18n/core'
import { searchOptionMatcher } from './searchOptions'

const BUYERS_PER_PAGE = 15

function buyerSearchEntry({ name, phone, address, tax_number }) {
  return {
    title: name,
    details: [phone, address, tax_number].filter(Boolean),
    phones: phone ? phone.replace(/\s+(?=\+)/g, ';').split(/[,;/\r\n]+/) : [],
  }
}

export function BuyerDirectory({ buyers, canUpdate, formatBalance, open }) {
  const controls = useListControls(buyers, buyerSearchEntry, BUYERS_PER_PAGE, searchOptionMatcher)

  return <section className="sales-buyers" aria-label={t('Список покупателей')}>
    <ListControls {...controls} searchPlaceholder={t('Поиск по имени, названию, телефону, адресу или ИНН')}
      onPageChange={controls.setCurrentPage} onSearchChange={controls.setSearchQuery} />
    {controls.filteredCount > 0 ? <div className="sales-buyers-panel" data-can-edit={canUpdate}>
      <div className="sales-buyer-grid sales-buyer-columns" aria-hidden="true">
        <span>{t('Покупатель')}</span>
        <span>{t('Адрес')}</span>
        <span>{t('Баланс покупателя')}</span>
        {canUpdate && <span>{t('Действия')}</span>}
      </div>
      <ul className="sales-buyer-list" role="list">
        {controls.paginatedItems.map((buyer) => <li className="sales-buyer-grid sales-buyer-row" key={buyer.id}>
          <div className="sales-buyer-identity">
            <strong>{buyer.name}</strong>
            {buyer.phone && <span>{buyer.phone}</span>}
            {(!buyer.phone || !buyer.address) && <small>{t('Заполните телефон и адрес')}</small>}
          </div>
          <span className="sales-buyer-address">{buyer.address || '—'}</span>
          <button type="button" className="secondary-button sales-buyer-balance"
            aria-label={`${t('Баланс покупателя')}: ${buyer.name} · ${formatBalance(buyer.balance)}`}
            onClick={() => open({ mode: 'balance', id: buyer.id })}>
            <span>{t('Баланс покупателя')}</span>
            {formatBalance(buyer.balance)}
          </button>
          {canUpdate && <button type="button" className="secondary-button sales-buyer-edit"
            aria-label={`${t('Редактировать')} · ${buyer.name}`}
            onClick={() => open({ mode: 'edit', id: buyer.id })}>{t('Редактировать')}</button>}
        </li>)}
      </ul>
    </div> : <p className="empty-state" role="status">{t(buyers.length ? 'Покупатели не найдены.' : 'Нет записей')}</p>}
  </section>
}
