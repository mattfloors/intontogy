import { InlineNotification, Button, Loading } from '@carbon/react'
import { useQuery } from '@tanstack/react-query'
import { UserManager, WebStorageStateStore } from 'oidc-client-ts'
import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { api, setTokenProvider, setUnauthorizedHandler, type Me } from './api'

// VITE_AUTH=off skips the login (development against a backend started with EASY_AUTH=off).
const AUTH_OFF = import.meta.env.VITE_AUTH === 'off'

const manager = AUTH_OFF
  ? null
  : new UserManager({
      authority: import.meta.env.VITE_OIDC_AUTHORITY ?? 'http://localhost:8080/realms/easy',
      client_id: import.meta.env.VITE_OIDC_CLIENT_ID ?? 'easy-app-web',
      redirect_uri: `${window.location.origin}/`,
      post_logout_redirect_uri: `${window.location.origin}/`,
      response_type: 'code', // authorization code + PKCE: no secret and no token in the URL
      scope: 'openid profile',
      automaticSilentRenew: true,
      userStore: new WebStorageStateStore({ store: window.sessionStorage }),
    })

function login() {
  return manager!.signinRedirect({ state: window.location.pathname + window.location.search })
}

let started: Promise<void> | null = null

/** Runs once (React StrictMode mounts twice, and an authorization code can be used only once). */
function bootstrap(): Promise<void> {
  started ??= (async () => {
    if (!manager) return
    setTokenProvider(async () => (await manager.getUser())?.access_token)
    setUnauthorizedHandler(() => void login())
    const params = new URLSearchParams(window.location.search)
    if (params.has('code') && params.has('state')) {
      const user = await manager.signinRedirectCallback()
      window.history.replaceState({}, '', typeof user.state === 'string' ? user.state : '/')
      return
    }
    const user = await manager.getUser()
    if (!user || user.expired) await login() // leaves the page; never returns to the caller
  })()
  started.catch(() => (started = null)) // allow "Try again" after a failure
  return started
}

type AuthValue = { me: Me; logout: () => void }
const AuthContext = createContext<AuthValue | null>(null)

export function useAuth(): AuthValue {
  const value = useContext(AuthContext)
  if (!value) throw new Error('useAuth must be used inside AuthProvider')
  return value
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const start = () => {
    setError(null)
    bootstrap().then(
      () => setReady(true),
      (e) => setError(`Cannot sign in: ${e instanceof Error ? e.message : String(e)}`),
    )
  }
  useEffect(start, [])

  const me = useQuery({ queryKey: ['me'], queryFn: api.me, enabled: ready, retry: false })

  if (error)
    return (
      <div className="page stack">
        <InlineNotification kind="error" title={error} hideCloseButton lowContrast />
        <Button onClick={start}>Try again</Button>
      </div>
    )
  if (me.error)
    return (
      <div className="page stack">
        <InlineNotification kind="error" title={String(me.error.message)} hideCloseButton lowContrast />
        <Button onClick={() => (manager ? manager.signoutRedirect() : window.location.reload())}>
          {manager ? 'Sign out' : 'Reload'}
        </Button>
      </div>
    )
  if (!me.data) return <Loading withOverlay description="Signing in" />

  return (
    <AuthContext.Provider value={{ me: me.data, logout: () => void manager?.signoutRedirect() }}>
      {children}
    </AuthContext.Provider>
  )
}
