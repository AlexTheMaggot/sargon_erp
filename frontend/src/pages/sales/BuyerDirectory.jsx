import { t } from '../../i18n/core'
import { SalesDirectory } from './SalesDirectory'

function buyerSearchEntry({ name, phone, address, tax_number }) {
  return {
    title: name,
    details: [phone, address, tax_number].filter(Boolean),
    phones: phone ? phone.replace(/\s+(?=\+)/g, ';').split(/[,;/\r\n]+/) : [],
  }
}

export function BuyerDirectory({ buyers, formatBalance, onOpenBalance, onEdit }) {
  return <SalesDirectory records={buyers} getSearchEntry={buyerSearchEntry} title="Список покупателей"
    searchLabel="Поиск по имени, названию, телефону, адресу или ИНН"
    columns={['Покупатель', 'Адрес', 'Баланс покупателя']} noResults="Покупатели не найдены." onEdit={onEdit}
    renderCells={(buyer) => {
      const balance = formatBalance(buyer.balance)
      return <>
        <div className="sales-directory-identity">
          <strong>{buyer.name}</strong>
          {buyer.phone && <span>{buyer.phone}</span>}
          {(!buyer.phone || !buyer.address) && <small>{t('Заполните телефон и адрес')}</small>}
        </div>
        <span className="sales-directory-detail">{buyer.address || '—'}</span>
        <button type="button" className="secondary-button sales-directory-value"
          aria-label={`${t('Баланс покупателя')}: ${buyer.name} · ${balance}`}
          onClick={() => onOpenBalance(buyer.id)}>
          <span className="sales-directory-mobile-label">{t('Баланс покупателя')}</span>
          {balance}
        </button>
      </>
    }} />
}
