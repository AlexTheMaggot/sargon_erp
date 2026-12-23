import { getAccountLanguage, setAccountLanguage, t } from '../../i18n/core'
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router'
import shenollLogo from '../../assets/SHENOLL.svg?no-inline'
import { LanguageSwitcher } from '../LanguageSwitcher/LanguageSwitcher'
import { DashboardShell } from '../Layout/DashboardShell'
import { useLanguage } from '../../i18n/useLanguage'
import { AccountLanguageContext } from '../../i18n/AccountLanguageContext'
import { apiRequest } from '../../api/client'
import { useLoginOptions } from '../../hooks/useLoginOptions'
import { AccessGroupsPage, AccessModulesPage, AccessPermissionsPage, AccessUsersPage } from '../../pages/access/AccessPages'
import { LoginJournalPage } from '../../pages/access/LoginJournalPage'
import { OverviewPage } from '../../pages/dashboard/OverviewPage'
import { CitiesPage, SuppliersPage } from '../../pages/directories/DirectoryPages'
import { LaboratoryAnalysesPage, RawMaterialReceiptsPage } from '../../pages/operations/OperationsPages'
import { BoilerLoadingPage, ChemicalMixersPage, NigrolTanksPage, PreheatingBoilersPage, ProcessingJournalPage, ProcessingWorkshopsPage, RawDieselTanksPage, RawSpindleTanksPage, ReceivingTanksPage, WorkshopLoadingPage, WorkshopTankLoadingPage } from '../../pages/processing/ProcessingPages'
import { workshopTankTransfers } from '../../constants/workshopTankTransfers'
import { receiverModule, receiverPath } from '../../constants/reactorReceivers'
import { ReactorReceiversPage } from '../../pages/processing/ReactorReceiversPage'
import { MixerDischargesPage } from '../../pages/processing/MixerDischargesPage'
import { chemicalMixerDischarges, sandMixerDischarges } from '../../constants/mixerDischarges'
import { WarehouseCategoriesPage, WarehouseInventoryPage, WarehouseIssuesPage, WarehouseItemsPage, WarehouseOverviewPage, WarehouseReceiptsPage, WarehousesPage, WarehouseTransfersPage, WarehouseUnitsPage } from '../../pages/warehouse/WarehousePages'
import { ChemicalMixerReagentsPage, ProductionLoadingPage } from '../../pages/warehouse/ProductionLoadingPage'
import { bentoniteLoadingPath, bentoniteLoadingTarget, chemicalMixerReagents, productionLoadingConfig } from '../../constants/productionLoading'
import { ProductionOutputPage } from '../../pages/warehouse/ProductionOutputPage'
import { OilFinishingPage } from '../../pages/processing/OilFinishingPage'
import { OilContainersPage } from '../../pages/processing/ProcessingPages'
import { oilContainerConfig, oilFinishingForms } from '../../constants/oilFinishing'
import { oilManufacturingConfig } from '../../constants/oilManufacturing'
import { OilManufacturingPage } from '../../pages/processing/OilManufacturingPage'
import { OilGradesPage } from '../../pages/processing/OilGradesPage'
import { ContainerReconciliationPage } from '../../pages/processing/ContainerReconciliationPage'
import { reconciliationModule, reconciliationPath } from '../../constants/containerReconciliation'
import { ProductionWorkspacePage } from '../../pages/production/ProductionWorkspacePage'
import { productionSections } from '../../constants/productionWorkspace'
import { salesModule, salesPages } from '../../constants/sales'
import { settlementsModule, settlementsPath } from '../../constants/supplierSettlements'
import './App.css'

const TOKEN_STORAGE_KEY = 'sargon_access_token'
const KnowledgePage = lazy(() => import('../../pages/knowledge/KnowledgePage').then((module) => ({ default: module.KnowledgePage })))
const SalesPage = lazy(() => import('../../pages/sales/SalesPage').then((module) => ({ default: module.SalesPage })))
const SupplierSettlementsPage = lazy(() => import('../../pages/finance/SupplierSettlementsPage'))

function getUserStartPath(user) {
  return user?.start_path || '/no-access'
}

function hasModuleAccess(user, moduleCode) {
  if (!moduleCode) {
    return true
  }
  return Boolean(user?.is_admin || user?.access?.[moduleCode]?.includes('view'))
}

function LoginPage({ onLogin }) {
  const navigate = useNavigate()
  const [username, setUsername] = useState('')
  const { logins, error: loginOptionsError, isLoading: isLoadingLogins, retry: retryLoginOptions } = useLoginOptions()
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [isLoading, setIsLoading] = useState(false)
  const canSubmit = logins.includes(username) && !isLoading
  const loginOptionsHint = loginOptionsError || (!isLoadingLogins && !logins.length ? 'Нет доступных логинов.' : '')

  async function handleSubmit(event) {
    event.preventDefault()
    if (!canSubmit) return
    setError('')
    setIsLoading(true)

    try {
      const response = await fetch('/api/auth/login/', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ username, password }),
      })
      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || t('Не удалось войти'))
      }

      const startPath = onLogin(data.access, data.user)
      navigate(startPath, { replace: true })
    } catch (loginError) {
      setError(loginError.message)
    } finally {
      setIsLoading(false)
    }
  }

  return (
    <main className="auth-page">
      <section className="auth-card" aria-labelledby="login-title">
        <div className="auth-card-header">
          <img className="brand-logo" src={shenollLogo} alt="Shenoll ERP" />
          <LanguageSwitcher variant="flags" />
        </div>
        <h1 id="login-title">{t('Вход в систему')}</h1>

        <form className="auth-form" onSubmit={handleSubmit}>
          <select
            aria-label={t('Логин')}
            aria-describedby={loginOptionsHint ? 'login-options-hint' : undefined}
            autoComplete="username"
            disabled={isLoading || !logins.length}
            name="username"
            onChange={(event) => setUsername(event.target.value)}
            required
            value={username}
          >
            <option disabled value="">{t(isLoadingLogins ? 'Загрузка списка логинов...' : 'Логин')}</option>
            {logins.map((login) => <option key={login} value={login}>{login}</option>)}
          </select>
          {loginOptionsHint && (
            <div className="login-options-status">
              <p className="login-options-hint" id="login-options-hint" role="status">{t(loginOptionsHint)}</p>
              <button className="secondary-button" type="button" onClick={retryLoginOptions}>{t('Повторить загрузку')}</button>
            </div>
          )}

          <input
            aria-label={t('Пароль')}
            autoComplete="current-password"
            name="password"
            onChange={(event) => setPassword(event.target.value)}
            placeholder={t('Пароль')}
            type="password"
            value={password}
          />

          {error && <p className="auth-error">{t(error)}</p>}

          <button disabled={!canSubmit} type="submit">
            {isLoading ? t('Входим...') : t('Войти')}
          </button>
        </form>
        <p className="auth-version">v0.3.0</p>
      </section>
    </main>
  )
}

function ProtectedRoute({ adminOnly = false, children, moduleCode, token, user }) {
  const location = useLocation()
  if (!token) {
    return <Navigate to="/login" replace />
  }
  if ((moduleCode || adminOnly) && !user) {
    return null
  }
  if (moduleCode && !hasModuleAccess(user, moduleCode)) {
    return <Navigate to={getUserStartPath(user) === location.pathname ? '/no-access' : getUserStartPath(user)} replace />
  }
  if (adminOnly && !user?.is_admin) {
    return <Navigate to={getUserStartPath(user) === location.pathname ? '/no-access' : getUserStartPath(user)} replace />
  }

  return children
}

function AppRoutes({ onLogin, onLogout, token, user }) {
  const hasToken = Boolean(token)
  const startPath = getUserStartPath(user)
  if (hasToken && !user) return null

  return (
    <Routes>
      <Route path="/login" element={hasToken ? <Navigate to={startPath} replace /> : <LoginPage onLogin={onLogin} />} />
      <Route path="/welcome" element={<ProtectedRoute moduleCode="dashboard" token={token} user={user}><OverviewPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/production" element={<ProtectedRoute moduleCode="production-workspace" token={token} user={user}><ProductionWorkspacePage onLogout={onLogout} user={user} /></ProtectedRoute>} />
      {salesPages.map((page) => <Route key={page.path} path={page.path} element={<ProtectedRoute moduleCode={salesModule} token={token} user={user}><Suspense fallback={<p className="empty-state">{t('Загрузка…')}</p>}><SalesPage key={page.section} page={page} onLogout={onLogout} token={token} user={user} /></Suspense></ProtectedRoute>} />)}
      <Route path="/sales/companies" element={<Navigate to="/sales/buyers" replace />} />
      <Route path="/sales/contacts" element={<Navigate to="/sales/buyers" replace />} />
      <Route path={settlementsPath} element={<ProtectedRoute moduleCode={settlementsModule} token={token} user={user}><Suspense fallback={<p className="empty-state">{t('Загрузка…')}</p>}><SupplierSettlementsPage onLogout={onLogout} token={token} user={user} /></Suspense></ProtectedRoute>} />
      {productionSections.map((section) => <Route key={section.id} path={`/production/${section.id}`} element={<ProtectedRoute moduleCode="production-workspace" token={token} user={user}><ProductionWorkspacePage sectionId={section.id} onLogout={onLogout} user={user} /></ProtectedRoute>} />)}
      <Route path="/no-access" element={<ProtectedRoute token={token} user={user}><DashboardShell title={t('Нет доступных разделов')} onLogout={onLogout} user={user}><section className="page-title access-page-title"><h1>{t('Нет доступных разделов')}</h1><p>{t('У вашей учётной записи нет доступных разделов. Обратитесь к администратору.')}</p></section></DashboardShell></ProtectedRoute>} />
      <Route path="/knowledge" element={<ProtectedRoute moduleCode="knowledge-base" token={token} user={user}><Suspense fallback={<p className="empty-state">{t('Загрузка…')}</p>}><KnowledgePage onLogout={onLogout} token={token} user={user} /></Suspense></ProtectedRoute>} />
      <Route path="/raw-material/receipts" element={<ProtectedRoute moduleCode="raw-material-receiving" token={token} user={user}><RawMaterialReceiptsPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/laboratory/analyses" element={<ProtectedRoute moduleCode="laboratory-analysis" token={token} user={user}><LaboratoryAnalysesPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/processing/boiler-loading" element={<ProtectedRoute moduleCode="boiler-loading" token={token} user={user}><BoilerLoadingPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/production/canister-loading" element={<ProtectedRoute moduleCode="canister-loading" token={token} user={user}><ProductionLoadingPage key="canisters" target="canisters" onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path={bentoniteLoadingPath} element={<ProtectedRoute moduleCode={productionLoadingConfig[bentoniteLoadingTarget].moduleCode} token={token} user={user}><ProductionLoadingPage key={bentoniteLoadingTarget} target={bentoniteLoadingTarget} onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path={chemicalMixerReagents.path} element={<ProtectedRoute moduleCode={chemicalMixerReagents.moduleCode} token={token} user={user}><ChemicalMixerReagentsPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      {[chemicalMixerDischarges, sandMixerDischarges].map((config) => <Route key={config.moduleCode} path={config.path} element={<ProtectedRoute moduleCode={config.moduleCode} token={token} user={user}><MixerDischargesPage key={config.moduleCode} config={config} onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />)}
      <Route path="/production/canister-output" element={<ProtectedRoute moduleCode="canister-output" token={token} user={user}><ProductionOutputPage key="canister-output" target="canisters" onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/production/cap-output" element={<ProtectedRoute moduleCode="cap-output" token={token} user={user}><ProductionOutputPage key="cap-output" target="caps" onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/production/cap-loading" element={<ProtectedRoute moduleCode="cap-loading" token={token} user={user}><ProductionLoadingPage key="caps" target="caps" onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/processing/workshop-loading" element={<ProtectedRoute moduleCode="workshop-loading" token={token} user={user}><WorkshopLoadingPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path={receiverPath} element={<ProtectedRoute moduleCode={receiverModule} token={token} user={user}><ReactorReceiversPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      {workshopTankTransfers.map((config) => <Route key={config.moduleCode} path={config.path} element={<ProtectedRoute moduleCode={config.moduleCode} token={token} user={user}><WorkshopTankLoadingPage key={config.moduleCode} config={config} onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />)}
      <Route path="/processing/receiving-tanks" element={<ProtectedRoute moduleCode="used-oil-processing" token={token} user={user}><ReceivingTanksPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/processing/preheating-boilers" element={<ProtectedRoute moduleCode="used-oil-processing" token={token} user={user}><PreheatingBoilersPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/processing/chemical-mixers" element={<ProtectedRoute moduleCode="used-oil-processing" token={token} user={user}><ChemicalMixersPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/processing/workshops" element={<ProtectedRoute moduleCode="used-oil-processing" token={token} user={user}><ProcessingWorkshopsPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/processing/raw-diesel-tanks" element={<ProtectedRoute moduleCode="used-oil-processing" token={token} user={user}><RawDieselTanksPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/processing/raw-spindle-tanks" element={<ProtectedRoute moduleCode="used-oil-processing" token={token} user={user}><RawSpindleTanksPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/processing/nigrol-tanks" element={<ProtectedRoute moduleCode="used-oil-processing" token={token} user={user}><NigrolTanksPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/processing/journal" element={<ProtectedRoute adminOnly token={token} user={user}><ProcessingJournalPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path={reconciliationPath} element={<ProtectedRoute moduleCode={reconciliationModule} token={token} user={user}><ContainerReconciliationPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      {Object.keys(oilFinishingForms).map((step) => <Route key={step} path={`/processing/${step}`} element={<ProtectedRoute moduleCode={step} token={token} user={user}><OilFinishingPage key={step} step={step} onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />)}
      {Object.keys(oilManufacturingConfig).map((step) => <Route key={step} path={`/oil-production/${step}`} element={<ProtectedRoute moduleCode={step} token={token} user={user}><OilManufacturingPage key={step} step={step} onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />)}
      <Route path="/oil-production/grades" element={<ProtectedRoute moduleCode="used-oil-processing" token={token} user={user}><OilGradesPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      {Object.entries(oilContainerConfig).map(([kind, config]) => <Route key={kind} path={`/processing/${config.path}`} element={<ProtectedRoute moduleCode="used-oil-processing" token={token} user={user}><OilContainersPage key={kind} kind={kind} onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />)}
      <Route path="/warehouse/overview" element={<ProtectedRoute moduleCode="warehouse-accounting" token={token} user={user}><WarehouseOverviewPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/warehouse/receipts" element={<ProtectedRoute moduleCode="warehouse-accounting" token={token} user={user}><WarehouseReceiptsPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/warehouse/issues" element={<ProtectedRoute moduleCode="warehouse-accounting" token={token} user={user}><WarehouseIssuesPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/warehouse/transfers" element={<ProtectedRoute moduleCode="warehouse-accounting" token={token} user={user}><WarehouseTransfersPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/warehouse/inventory" element={<ProtectedRoute moduleCode="warehouse-accounting" token={token} user={user}><WarehouseInventoryPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/warehouse/settings/items" element={<ProtectedRoute moduleCode="warehouse-settings" token={token} user={user}><WarehouseItemsPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/warehouse/settings/categories" element={<ProtectedRoute moduleCode="warehouse-settings" token={token} user={user}><WarehouseCategoriesPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/warehouse/settings/units" element={<ProtectedRoute moduleCode="warehouse-settings" token={token} user={user}><WarehouseUnitsPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/warehouse/settings/warehouses" element={<ProtectedRoute moduleCode="warehouse-settings" token={token} user={user}><WarehousesPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/directories/cities" element={<ProtectedRoute moduleCode="access" token={token} user={user}><CitiesPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/directories/suppliers" element={<ProtectedRoute moduleCode="suppliers" token={token} user={user}><SuppliersPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/access" element={<ProtectedRoute moduleCode="access" token={token} user={user}><Navigate to="/access/users" replace /></ProtectedRoute>} />
      <Route path="/access/users" element={<ProtectedRoute moduleCode="access" token={token} user={user}><AccessUsersPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/access/login-journal" element={<ProtectedRoute adminOnly token={token} user={user}><LoginJournalPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/access/groups" element={<ProtectedRoute moduleCode="access" token={token} user={user}><AccessGroupsPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/access/modules" element={<ProtectedRoute moduleCode="access" token={token} user={user}><AccessModulesPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="/access/permissions" element={<ProtectedRoute moduleCode="access" token={token} user={user}><AccessPermissionsPage onLogout={onLogout} token={token} user={user} /></ProtectedRoute>} />
      <Route path="*" element={<Navigate to={hasToken ? startPath : '/login'} replace />} />
    </Routes>
  )
}

function AppContent() {
  useLanguage()
  const navigate = useNavigate()
  const [token, setToken] = useState(() => localStorage.getItem(TOKEN_STORAGE_KEY))
  const [user, setUser] = useState(null)
  const [languageSaveState, setLanguageSaveState] = useState('idle')
  const languageSave = useRef(null)

  const resetAccountLanguage = useCallback(() => {
    languageSave.current = null
    setLanguageSaveState('idle')
    setAccountLanguage(null)
  }, [])

  useEffect(() => {
    if (!token) {
      return undefined
    }

    let isCancelled = false

    async function validateToken() {
      const saveAtStart = languageSave.current
      const canRestoreLanguage = !saveAtStart?.pending
      try {
        const response = await fetch('/api/auth/me/', {
          headers: {
            Authorization: `Bearer ${token}`,
          },
        })

        if (!isCancelled && !response.ok) {
          localStorage.removeItem(TOKEN_STORAGE_KEY)
          resetAccountLanguage()
          setToken(null)
          setUser(null)
          navigate('/login', { replace: true })
          return
        }

        if (!isCancelled) {
          const data = await response.json()
          if (isCancelled) return
          if (canRestoreLanguage && languageSave.current === saveAtStart) {
            setAccountLanguage(data.user.interface_language)
          }
          setUser(data.user)
        }
      } catch {
        // Keep the current token if the network is temporarily unavailable.
      }
    }

    validateToken()

    return () => {
      isCancelled = true
    }
  }, [navigate, resetAccountLanguage, token])

  function handleLogin(nextToken, nextUser) {
    localStorage.setItem(TOKEN_STORAGE_KEY, nextToken)
    setAccountLanguage(nextUser.interface_language)
    setToken(nextToken)
    setUser(nextUser)
    return getUserStartPath(nextUser)
  }

  function handleLogout() {
    localStorage.removeItem(TOKEN_STORAGE_KEY)
    resetAccountLanguage()
    setToken(null)
    setUser(null)
    navigate('/login', { replace: true })
  }

  async function handleAccountLanguage(nextLanguage) {
    const previousLanguage = getAccountLanguage()
    if (!token || languageSave.current?.pending || previousLanguage === nextLanguage) return

    const request = { pending: true }
    languageSave.current = request
    setAccountLanguage(nextLanguage)
    setLanguageSaveState('saving')

    try {
      await apiRequest('/api/auth/me/language/', token, {
        method: 'PATCH',
        body: JSON.stringify({ interface_language: nextLanguage }),
      })
      if (languageSave.current === request) setLanguageSaveState('idle')
    } catch {
      if (languageSave.current === request) {
        setAccountLanguage(previousLanguage)
        setLanguageSaveState('error')
      }
    } finally {
      request.pending = false
    }
  }

  const accountLanguage = token && user
    ? { onSelect: handleAccountLanguage, state: languageSaveState }
    : null

  return (
    <AccountLanguageContext.Provider value={accountLanguage}>
      <AppRoutes onLogin={handleLogin} onLogout={handleLogout} token={token} user={user} />
    </AccountLanguageContext.Provider>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <AppContent />
    </BrowserRouter>
  )
}
