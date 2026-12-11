import { useState } from 'react'
import { t } from '../../i18n/core'

function normalizeSearchText(value) {
  return String(value ?? '').toLowerCase().trim()
}

function supplierSearchText(supplier) {
  return [supplier.company_name, supplier.city?.name, supplier.address, supplier.phone].join(' ')
}

export function SearchableSupplierSelect({ disabled, onChange, resetSelectionOnInput = false, suppliers, value }) {
  const [searchQuery, setSearchQuery] = useState('')
  const normalizedQuery = normalizeSearchText(searchQuery)
  const selectedSupplier = suppliers.find((supplier) => String(supplier.id) === String(value))
  const showResults = !disabled && normalizedQuery.length >= 3 && !(resetSelectionOnInput && selectedSupplier)
  const filteredSuppliers = showResults
    ? suppliers.filter((supplier) => normalizeSearchText(supplierSearchText(supplier)).includes(normalizedQuery)).slice(0, 5)
    : []

  function handleInput(event) {
    const query = event.target.value
    if (resetSelectionOnInput && selectedSupplier && query !== selectedSupplier.company_name) onChange('')
    setSearchQuery(query)
  }

  function handleSupplierSelect(supplier) {
    onChange(supplier.id)
    setSearchQuery(supplier.company_name)
  }

  return (
    <div className="searchable-select">
      <label>
        <span>{t('Поставщик')}</span>
        <input
          disabled={disabled}
          placeholder={t('Слепой поиск по поставщику, городу, адресу или телефону')}
          type="search"
          value={searchQuery}
          onChange={handleInput}
        />
      </label>
      {selectedSupplier && <p className="selected-supplier">{t('Выбран: ')}{selectedSupplier.company_name} · {selectedSupplier.city?.name || t('город не указан')}</p>}
      {!disabled && !selectedSupplier && <p className="select-hint">{t('Выберите поставщика из результатов поиска.')}</p>}
      {showResults && (
        <div className="supplier-results">
          {filteredSuppliers.map((supplier) => (
            <button key={supplier.id} type="button" onClick={() => handleSupplierSelect(supplier)}>
              <strong>{supplier.company_name}</strong>
              <span>{supplier.city?.name || t('Город не указан')} · {supplier.address || t('Адрес не указан')} · {supplier.phone || t('Телефон не указан')}</span>
            </button>
          ))}
          {!filteredSuppliers.length && <p className="select-hint">{t('Поставщики не найдены.')}</p>}
        </div>
      )}
      {!disabled && normalizedQuery.length > 0 && normalizedQuery.length < 3 && <p className="select-hint">{t('Введите минимум 3 символа для поиска.')}</p>}
    </div>
  )
}
