export function buyerOptions(buyerType, companies, contacts) {
  if (buyerType === 'company') {
    const contactsById = new Map(contacts.map((contact) => [contact.id, contact]))
    return companies.map((company) => {
      const linkedContacts = company.contact_ids.map((id) => contactsById.get(id)).filter(Boolean)
      return {
        id: company.id,
        title: company.name,
        details: [company.address, ...linkedContacts.map(({ full_name, phone }) => [full_name, phone].filter(Boolean).join(' · '))].filter(Boolean),
        phones: linkedContacts.map((contact) => contact.phone),
      }
    })
  }

  const companiesByContact = new Map()
  for (const company of companies) {
    const companyDetails = [company.name, company.address].filter(Boolean).join(' · ')
    for (const contactId of company.contact_ids) {
      const linkedCompanies = companiesByContact.get(contactId) ?? []
      linkedCompanies.push(companyDetails)
      companiesByContact.set(contactId, linkedCompanies)
    }
  }
  return contacts.map((contact) => ({
    id: contact.id,
    title: contact.full_name,
    details: [contact.phone, ...(companiesByContact.get(contact.id) ?? [])].filter(Boolean),
    phones: [contact.phone],
  }))
}
