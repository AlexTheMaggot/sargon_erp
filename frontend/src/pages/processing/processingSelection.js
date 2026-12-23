export function resolveAvailableId(value, options) {
  const selectedId = String(value ?? '')
  if (options.some((option) => String(option.id) === selectedId)) return selectedId
  return options.length === 1 ? String(options[0].id) : ''
}

export function reconcileProcessingSelections(form, optionsByField) {
  const updates = Object.fromEntries(Object.entries(optionsByField).map(([field, options]) => [
    field, resolveAvailableId(form[field], options),
  ]))
  if (Object.entries(updates).every(([field, value]) => form[field] === value)) return form
  return { ...form, ...updates, ...('idempotency_key' in form ? { idempotency_key: '' } : {}) }
}
