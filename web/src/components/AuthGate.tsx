import { useEffect, useState, type ReactNode } from 'react'
import type { User } from 'oidc-client-ts'
import { Bell, Clock, LogIn, Route } from 'lucide-react'
import { apiClient, setAccessToken } from '../services/api'
import { authManager, restoreSession, signIn, signUp } from '../services/auth'
import '../styles/auth.css'

function AccountGate({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>()
  const [error, setError] = useState('')
  const [redirecting, setRedirecting] = useState<'login' | 'signup' | null>(null)

  async function startAuth(action: 'login' | 'signup') {
    setRedirecting(action)
    setError('')
    try {
      await (action === 'login' ? signIn() : signUp())
    } catch {
      setError('Could not open ' + (action === 'login' ? 'sign-in' : 'signup') + '. Please try again.')
      setRedirecting(null)
    }
  }

  useEffect(() => {
    if (!apiClient.hasLiveBaseUrl()) {
      setError('The trip API is not configured.')
      setUser(null)
      return
    }
    let active = true
    let unsubscribe: (() => void)[] = []
    const update = (session: User | null) => {
      if (!active) return
      const valid = session && !session.expired ? session : null
      setAccessToken(valid?.access_token ?? '', valid?.expires_at)
      setUser(valid)
    }
    try {
      const auth = authManager()
      unsubscribe = [
        auth.events.addUserLoaded(update),
        auth.events.addUserUnloaded(() => update(null)),
        auth.events.addAccessTokenExpired(() => update(null)),
      ]
      void restoreSession().then(update, () => {
        if (active) setError('Could not sign in. Please try again.')
        update(null)
      })
    } catch {
      setError('Sign-in is not configured.')
      update(null)
    }
    return () => {
      active = false
      unsubscribe.forEach((remove) => remove())
    }
  }, [])

  if (user) return children
  const checking = user === undefined
  return (
    <main className="auth-shell">
      <section className="auth-card" aria-label="Sign in">
        <div className="auth-brand">
          <img src="/mark.svg" alt="" width="36" />
          <span>Railient</span>
        </div>
        {checking ? (
          <div className="auth-status" role="status">
            <span className="auth-spinner" aria-hidden="true" />
            Checking your session…
          </div>
        ) : (
          <>
            <h1>Track your connection</h1>
            <p className="auth-lead">
              See how much time you’ll have to change trains, even when the first one runs late.
            </p>
            {error && (
              <p className="auth-error" role="alert">
                {error}
              </p>
            )}
            <button
              type="button"
              className="auth-btn"
              disabled={!!redirecting}
              onClick={() => void startAuth('login')}
            >
              <LogIn size={17} />
              {redirecting === 'login' ? 'Opening sign-in…' : 'Sign in'}
            </button>
            <p className="auth-hint">
              New to Railient?{' '}
              <button type="button" disabled={!!redirecting} onClick={() => void startAuth('signup')}>
                {redirecting === 'signup' ? 'Opening signup…' : 'Create account'}
              </button>
            </p>
            <ul className="auth-points">
              <li>
                <Route />
                Check both trains at a glance
              </li>
              <li>
                <Bell />
                Get alerts when a transfer turns risky
              </li>
              <li>
                <Clock />
                Find another train if you miss yours
              </li>
            </ul>
          </>
        )}
      </section>
    </main>
  )
}

export function AuthGate({ children }: { children: ReactNode }) {
  return apiClient.isMockMode() ? children : <AccountGate>{children}</AccountGate>
}
