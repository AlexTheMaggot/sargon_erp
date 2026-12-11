import { useMemo, useState } from 'react'

const DEFAULT_PAGE_SIZE = 10

function normalizeSearchText(value) {
  return String(value ?? '').toLowerCase().trim()
}

function searchTextMatcher(query) {
  return (text) => normalizeSearchText(text).includes(query)
}

export function useListControls(items, getSearchText, pageSize = DEFAULT_PAGE_SIZE, createMatcher = searchTextMatcher) {
  const [searchQuery, setSearchQuery] = useState('')
  const [currentPage, setCurrentPage] = useState(1)
  const normalizedQuery = normalizeSearchText(searchQuery)

  const filteredItems = useMemo(() => {
    if (!normalizedQuery) {
      return items
    }

    const matchesSearch = createMatcher(normalizedQuery)
    return items.filter((item) => matchesSearch(getSearchText(item)))
  }, [createMatcher, getSearchText, items, normalizedQuery])

  const pageCount = Math.max(1, Math.ceil(filteredItems.length / pageSize))
  const safeCurrentPage = Math.min(currentPage, pageCount)

  const paginatedItems = useMemo(() => {
    const startIndex = (safeCurrentPage - 1) * pageSize
    return filteredItems.slice(startIndex, startIndex + pageSize)
  }, [filteredItems, pageSize, safeCurrentPage])

  function handleSearchChange(nextQuery) {
    setSearchQuery(nextQuery)
    setCurrentPage(1)
  }

  function handlePageChange(nextPage) {
    setCurrentPage(Math.min(Math.max(nextPage, 1), pageCount))
  }

  return {
    currentPage: safeCurrentPage,
    filteredCount: filteredItems.length,
    pageCount,
    paginatedItems,
    searchQuery,
    setCurrentPage: handlePageChange,
    setSearchQuery: handleSearchChange,
    totalCount: items.length,
  }
}
