export function normalizeSearchText(value) {
  return value.normalize('NFKC').toLowerCase().replace(/ё/g, 'е').replace(/[‘’ʼʻ]/g, "'").replace(/\s+/g, ' ').trim()
}

function phoneDigits(value) {
  return value.replace(/\D/g, '')
}

export function searchOptionMatcher(query) {
  const normalized = normalizeSearchText(query)
  const digits = phoneDigits(normalized)
  const isPhoneQuery = /^[+\d ().-]+$/.test(normalized) && digits.length >= 3
  const words = normalized.split(' ')
  return (option) => {
    const searchable = normalizeSearchText([option.title, ...(option.details ?? [])].join(' '))
    return words.every((word) => searchable.includes(word))
      || (isPhoneQuery && option.phones?.some((phone) => phoneDigits(phone).includes(digits)))
  }
}

export function findSearchOptions(options, query, minimumLength) {
  if (normalizeSearchText(query).length < minimumLength) return []

  const matchesSearch = searchOptionMatcher(query)
  const results = []
  for (const option of options) {
    if (matchesSearch(option)) {
      results.push(option)
      if (results.length === 5) break
    }
  }
  return results
}
