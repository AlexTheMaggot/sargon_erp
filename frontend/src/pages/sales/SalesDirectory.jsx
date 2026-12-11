import { ListControls } from '../../components/ListControls/ListControls'
import { useListControls } from '../../hooks/useListControls'
import { t } from '../../i18n/core'
import { searchOptionMatcher } from './searchOptions'

const PAGE_SIZE = 15

export function SalesDirectory({ records, getSearchEntry, title, searchLabel, columns, noResults, renderCells, onEdit }) {
  const controls = useListControls(records, getSearchEntry, PAGE_SIZE, searchOptionMatcher)

  return <section className="sales-directory" aria-label={t(title)}>
    <ListControls {...controls} searchPlaceholder={t(searchLabel)}
      onPageChange={controls.setCurrentPage} onSearchChange={controls.setSearchQuery} />
    {controls.filteredCount > 0 ? <div className="sales-directory-panel" data-can-edit={Boolean(onEdit)}>
      <div className="sales-directory-grid sales-directory-columns" aria-hidden="true">
        {columns.map((column) => <span key={column}>{t(column)}</span>)}
        {onEdit && <span>{t('Действия')}</span>}
      </div>
      <ul className="sales-directory-list" role="list">
        {controls.paginatedItems.map((record) => <li className="sales-directory-grid sales-directory-row" key={record.id}>
          {renderCells(record)}
          {onEdit && <button type="button" className="secondary-button sales-directory-edit"
            aria-label={`${t('Редактировать')} · ${record.name}`}
            onClick={() => onEdit(record.id)}>{t('Редактировать')}</button>}
        </li>)}
      </ul>
    </div> : <p className="empty-state" role="status">{t(records.length ? noResults : 'Нет записей')}</p>}
  </section>
}
