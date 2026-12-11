export const salesModule = 'sales'
export const salesPages = [
  { path: '/sales', label: 'Сделки', section: 'deals' },
  { path: '/sales/products', label: 'Каталог продаж', section: 'products' },
  { path: '/sales/companies', label: 'Компании', section: 'companies' },
  { path: '/sales/contacts', label: 'Контакты', section: 'contacts' },
]

export const salesStages = [
  ['draft', 'Черновик'], ['confirmed', 'Согласована'], ['shipped', 'Отгружена'], ['cancelled', 'Отменена'],
]

export const salesTerms = [
  ['prepaid', 'Предоплата'], ['postpaid', 'Постоплата'], ['mixed', 'Предоплата и постоплата'],
]

export const emptySalesForms = {
  contacts: { full_name: '', phone: '', comment: '' },
  companies: { name: '', address: '', tax_number: '', comment: '', contact_ids: [] },
  products: { name: '', kind: 'bulk', price: '', tank_ids: [], item_id: '', is_active: true },
  deals: { buyer_type: 'company', buyer_id: '', comment: '' },
}
