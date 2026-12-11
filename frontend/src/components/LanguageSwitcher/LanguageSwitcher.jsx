import { useContext } from 'react'
import { AccountLanguageContext } from '../../i18n/AccountLanguageContext'
import { languages, setLanguage, t } from '../../i18n/core'
import { useLanguage } from '../../i18n/useLanguage'
import russianFlag from '../../assets/flags/ru.svg?no-inline'
import uzbekFlag from '../../assets/flags/uz.svg?no-inline'
import './LanguageSwitcher.css'

const languageFlags = { ru: russianFlag, uz: uzbekFlag }

export function LanguageSwitcher({ variant = 'select' }) {
  const language = useLanguage()
  const account = useContext(AccountLanguageContext)
  const onSelect = account?.onSelect ?? setLanguage
  const isSaving = account?.state === 'saving'
  const error = account?.state === 'error' && (
    <p className="language-switcher-error" role="alert">{t('Не удалось сохранить язык интерфейса. Повторите попытку.')}</p>
  )
  if (variant === 'flags') {
    return (
      <div className="language-switcher language-switcher--flags" role="group" aria-label={t('Язык интерфейса')}>
        {languages.map((item) => (
          <button
            key={item.code}
            className="language-flag-button"
            type="button"
            lang={item.code}
            aria-label={t(item.label)}
            aria-pressed={language === item.code}
            aria-disabled={isSaving}
            title={t(item.label)}
            onClick={() => onSelect(item.code)}
          >
            <img src={languageFlags[item.code]} alt="" aria-hidden="true" width="30" height="20" />
          </button>
        ))}
        {error}
      </div>
    )
  }
  return (
    <label className="language-switcher">
      <span>{t('Язык интерфейса')}</span>
      <select aria-label={t('Язык интерфейса')} disabled={isSaving} value={language} onChange={(event) => onSelect(event.target.value)}>
        {languages.map((item) => <option key={item.code} value={item.code} lang={item.code}>{item.label}</option>)}
      </select>
      {error}
    </label>
  )
}
