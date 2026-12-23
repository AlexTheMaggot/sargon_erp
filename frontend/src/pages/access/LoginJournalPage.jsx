import { useEffect, useState } from 'react'
import { apiRequest } from '../../api/client'
import { DashboardShell } from '../../components/Layout/DashboardShell'
import { ListControls } from '../../components/ListControls/ListControls'
import { getLocale, t } from '../../i18n/core'
import './LoginJournalPage.css'

const initialFilters = { query: '', group: '', date_from: '', date_to: '', page: 1 }
const emptyResult = { items: [], page: 1, page_count: 1, filtered_count: 0, total_count: 0 }

function formatLoginDate(value) {
  return new Intl.DateTimeFormat(getLocale(), {
    timeZone: 'Asia/Samarkand', dateStyle: 'short', timeStyle: 'medium',
  }).format(new Date(value))
}

export function LoginJournalPage({ onLogout, token, user }) {
  const [filters, setFilters] = useState(initialFilters)
  const [result, setResult] = useState({ key: '', data: emptyResult, error: '' })
  const params = new URLSearchParams(Object.entries(filters).filter(([, value]) => value !== '')).toString()
  const loading = result.key !== params
  const { data, error } = loading ? { data: emptyResult, error: '' } : result

  useEffect(() => {
    const controller = new AbortController()
    const timer = setTimeout(() => {
      apiRequest(`/api/access/login-journal/?${params}`, token, { cache: 'no-store', signal: controller.signal })
        .then((data) => {
          if (!controller.signal.aborted) setResult({ key: params, data, error: '' })
        })
        .catch((requestError) => {
          if (!controller.signal.aborted) setResult({ key: params, data: emptyResult, error: requestError.message })
        })
    }, 200)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [params, token])

  function updateFilter(name, value) {
    setFilters((current) => ({ ...current, [name]: value, page: 1 }))
  }

  return (
    <DashboardShell title={t('Журнал входов')} onLogout={onLogout} user={user}>
      <section className="page-title access-page-title">
        <h1>{t('Журнал входов')}</h1>
        <p>{t('История успешной авторизации в ERP и MCP.')}</p>
      </section>
      <section className="access-grid">
        <article className="access-card login-journal-card" aria-busy={loading}>
          <div className="login-journal-filters">
            <label className="list-search">
              <span>{t('Группа доступа')}</span>
              <input type="search" value={filters.group} maxLength={120} placeholder={t('Введите название группы')} onChange={(event) => updateFilter('group', event.target.value)} />
            </label>
            <label className="list-search">
              <span>{t('Дата с')}</span>
              <input type="date" value={filters.date_from} max={filters.date_to || undefined} onChange={(event) => updateFilter('date_from', event.target.value)} />
            </label>
            <label className="list-search">
              <span>{t('Дата по')}</span>
              <input type="date" value={filters.date_to} min={filters.date_from || undefined} onChange={(event) => updateFilter('date_to', event.target.value)} />
            </label>
            <button className="secondary-button" type="button" onClick={() => setFilters(initialFilters)}>{t('Сбросить фильтры')}</button>
          </div>
          <ListControls
            currentPage={data.page}
            filteredCount={data.filtered_count}
            onPageChange={(page) => setFilters((current) => ({ ...current, page }))}
            onSearchChange={(query) => updateFilter('query', query)}
            pageCount={data.page_count}
            searchPlaceholder={t('Поиск по сотруднику')}
            searchQuery={filters.query}
            totalCount={data.total_count}
          />
          {error && <p className="access-error" role="alert">{t(error)}</p>}
          {loading && <p className="empty-state" role="status">{t('Загрузка данных…')}</p>}
          {!loading && !error && (
            data.items.length ? (
              <div className="login-journal-table" tabIndex={0} aria-label={t('Журнал входов')}>
                <table>
                  <thead>
                    <tr>
                      {['Дата и время', 'Логин', 'ФИО', 'Группа доступа', 'IP-адрес', 'Браузер', 'Операционная система', 'Способ входа'].map((label) => <th scope="col" key={label}>{t(label)}</th>)}
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((entry) => (
                      <tr key={entry.id}>
                        <td><time dateTime={entry.created_at}>{formatLoginDate(entry.created_at)}</time></td>
                        <td><strong>{entry.username}</strong></td>
                        <td>{entry.full_name || '—'}</td>
                        <td>{entry.group_name || t('Без группы')}</td>
                        <td>{entry.ip_address || '—'}</td>
                        <td>{entry.browser || t('Неизвестно')}</td>
                        <td>{entry.operating_system || t('Неизвестно')}</td>
                        <td><span className="login-journal-method">{entry.method === 'mcp' ? 'MCP' : 'ERP'}</span></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : <p className="empty-state">{t('По вашему запросу ничего не найдено.')}</p>
          )}
        </article>
      </section>
    </DashboardShell>
  )
}
