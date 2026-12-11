import { useMemo } from 'react'
import { SalesSearch } from './SalesSearch'

export function BuyerSearch({ buyers, ...props }) {
  const options = useMemo(() => buyers.map(({ id, name, phone, address }) => ({
    id, title: name, details: [phone, address].filter(Boolean), phones: [phone],
  })), [buyers])
  return <SalesSearch {...props}
    label="Покупатель"
    placeholder="Поиск по имени, названию, телефону или адресу"
    hint="Введите минимум 3 символа для поиска."
    noResults="Покупатели не найдены."
    minimumLength={3}
    options={options} />
}
