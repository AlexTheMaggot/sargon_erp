import { salesModes } from '../../constants/sales'
import { t } from '../../i18n/core'
import { SalesDirectory } from './SalesDirectory'

export function ProductDirectory({ products, formatPrice, onEdit }) {
  return <SalesDirectory records={products} title="Список товаров" searchLabel="Поиск по названию или виду продажи"
    getSearchEntry={(product) => ({ title: product.name, details: [t(salesModes[product.kind])] })}
    columns={['Товар', 'Вид продажи', 'Цена']} noResults="Товары не найдены." onEdit={onEdit}
    renderCells={(product) => <>
      <div className="sales-directory-identity">
        <strong>{product.name}</strong>
        {!product.is_active && <small>{t('Неактивен')}</small>}
      </div>
      <span className="sales-directory-detail">{t(salesModes[product.kind])}</span>
      <div className="sales-directory-value">
        <span className="sales-directory-mobile-label">{t('Цена')}</span>
        <strong>{formatPrice(product.price)} / {t(product.kind === 'bulk' ? 'л' : 'шт.')}</strong>
      </div>
    </>} />
}
