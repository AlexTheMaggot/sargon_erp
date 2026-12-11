import { useMemo } from 'react'
import { buyerOptions } from './buyerLookup'
import { SalesSearch } from './SalesSearch'

export function BuyerSearch({ buyerType, companies, contacts, ...props }) {
  const options = useMemo(() => buyerOptions(buyerType, companies, contacts), [buyerType, companies, contacts])
  return <SalesSearch {...props}
    label={buyerType === 'company' ? 'Компания' : 'Контакт'}
    placeholder="Поиск по имени, компании, телефону или адресу"
    hint="Введите минимум 3 символа для поиска."
    noResults="Покупатели не найдены."
    minimumLength={3}
    options={options} />
}
