import { useEffect, useRef, useState } from 'react'
import { t } from '../../i18n/core'
import { findSearchOptions, normalizeSearchText } from './searchOptions'

export function SalesSearch({ label, placeholder, hint, noResults, options, onChange, value, minimumLength = 1, disabled }) {
  const [query, setQuery] = useState('')
  const selectionRef = useRef(null)
  const focusSelection = useRef(false)
  const selected = options.find((option) => option.id === value)
  const canSearch = normalizeSearchText(query).length >= minimumLength
  const results = selected || disabled || !canSearch ? [] : findSearchOptions(options, query, minimumLength)

  useEffect(() => {
    if (focusSelection.current) {
      focusSelection.current = false
      selectionRef.current?.focus({ preventScroll: true })
    }
  }, [value])

  return <div className="searchable-select sales-search">
    <label>
      <span>{t(label)}</span>
      <input
        autoComplete="off"
        disabled={disabled}
        placeholder={t(placeholder)}
        type="search"
        value={selected?.title ?? query}
        onChange={(event) => {
          onChange('')
          setQuery(event.target.value)
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter') event.preventDefault()
        }}
      />
    </label>
    {selected ? (
      <p className="selected-supplier" ref={selectionRef} role="status" tabIndex={-1}>{t('Выбран: ')}{selected.title}</p>
    ) : !disabled && (
      <>
        {!canSearch && hint && <p className="select-hint">{t(hint)}</p>}
        {canSearch && (
          <div className="supplier-results">
            {results.map((option) => (
              <button key={option.id} type="button" onClick={() => {
                focusSelection.current = true
                onChange(option.id)
                setQuery(option.title)
              }}>
                <strong>{option.title}</strong>
                {option.details?.length > 0 && <span>{option.details.join(' · ')}</span>}
              </button>
            ))}
            {!results.length && <p className="select-hint" role="status">{t(noResults)}</p>}
          </div>
        )}
      </>
    )}
  </div>
}
