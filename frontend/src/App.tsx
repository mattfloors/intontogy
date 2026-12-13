import { Button, Header, HeaderGlobalBar, HeaderName, HeaderNavigation, HeaderMenuItem, Tag, Theme } from '@carbon/react'
import { Link, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { useAuth } from './auth'
import ActionsPage from './pages/ActionsPage'
import HistoryPage from './pages/HistoryPage'
import InstancesPage from './pages/InstancesPage'
import MaximoPage from './pages/MaximoPage'
import OntologyPage from './pages/OntologyPage'

export default function App() {
  const { pathname } = useLocation()
  const { me, logout } = useAuth()
  return (
    <Theme theme="white">
      <Header aria-label="easy-app">
        <HeaderName as={Link} to="/" prefix="">
          easy-app
        </HeaderName>
        <HeaderNavigation aria-label="Main">
          <HeaderMenuItem as={Link} to="/ontology" isCurrentPage={pathname.startsWith('/ontology')}>
            Ontology
          </HeaderMenuItem>
          <HeaderMenuItem as={Link} to="/actions" isCurrentPage={pathname.startsWith('/actions')}>
            Actions
          </HeaderMenuItem>
          <HeaderMenuItem as={Link} to="/maximo" isCurrentPage={pathname.startsWith('/maximo')}>
            Maximo
          </HeaderMenuItem>
          <HeaderMenuItem as={Link} to="/history" isCurrentPage={pathname.startsWith('/history')}>
            History
          </HeaderMenuItem>
          <HeaderMenuItem as={Link} to="/instances" isCurrentPage={pathname.startsWith('/instances')}>
            Instances
          </HeaderMenuItem>
        </HeaderNavigation>
        <HeaderGlobalBar>
          <Tag type="gray" title={me.roles.join(', ')}>
            {me.name}
          </Tag>
          <Button kind="ghost" size="sm" onClick={logout}>
            Sign out
          </Button>
        </HeaderGlobalBar>
      </Header>
      <main className="page">
        <Routes>
          <Route path="/" element={<Navigate to="/ontology" replace />} />
          <Route path="/ontology" element={<OntologyPage />} />
          <Route path="/actions" element={<ActionsPage />} />
          <Route path="/maximo" element={<MaximoPage />} />
          <Route path="/history" element={<HistoryPage />} />
          <Route path="/instances" element={<InstancesPage />} />
        </Routes>
      </main>
    </Theme>
  )
}
