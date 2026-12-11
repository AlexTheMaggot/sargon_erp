export const salesModule = 'sales'
export const salesModes = { bulk: 'Розлив', packaged: 'В таре' }
export const salesPages = [
  { path: '/sales', label: 'Сделки', section: 'deals' },
  { path: '/sales/products', label: 'Каталог продаж', section: 'products' },
  { path: '/sales/buyers', label: 'Покупатели', section: 'buyers' },
]

export const salesStages = [
  ['draft', 'Черновик'], ['confirmed', 'Согласована'], ['shipped', 'Отгружена'], ['cancelled', 'Отменена'],
]

export const salesTerms = [
  ['prepaid', 'Предоплата'], ['postpaid', 'Постоплата'], ['mixed', 'Предоплата и постоплата'],
]

export const emptySalesForms = {
  buyers: { name: '', phone: '', address: '', tax_number: '', comment: '' },
  products: { name: '', kind: 'bulk', price: '', tank_ids: [], item_id: '', is_active: true },
  deals: { buyer_id: '', comment: '' },
}
