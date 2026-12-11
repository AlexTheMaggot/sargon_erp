export function normalizeSearchText(value) {
  return value.normalize('NFKC').toLowerCase().replace(/ё/g, 'е').replace(/[‘’ʼʻ]/g, "'").replace(/\s+/g, ' ').trim()
}

function phoneDigits(value) {
  return value.replace(/\D/g, '')
}

export function findSearchOptions(options, query, minimumLength) {
  const normalized = normalizeSearchText(query)
  if (normalized.length < minimumLength) return []

  const digits = phoneDigits(normalized)
  const isPhoneQuery = /^[+\d ().-]+$/.test(normalized) && digits.length >= 3
  const words = normalized.split(' ')
  const results = []
  for (const option of options) {
    const searchable = normalizeSearchText([option.title, ...(option.details ?? [])].join(' '))
    if (words.every((word) => searchable.includes(word))
      || (isPhoneQuery && option.phones?.some((phone) => phoneDigits(phone).includes(digits)))) {
      results.push(option)
      if (results.length === 5) break
    }
  }
  return results
}
