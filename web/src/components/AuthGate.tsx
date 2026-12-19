import { useEffect, useState, type ReactNode } from 'react'
import type { User } from 'oidc-client-ts'
import { Bell, Clock, LogIn, Route, TrainFront } from 'lucide-react'
import { apiClient, setAccessToken } from '../services/api'
import { authManager, restoreSession, signIn } from '../services/auth'
import '../styles/auth.css'

function AccountGate({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>()
  const [error, setError] = useState('')
  const [redirecting, setRedirecting] = useState(false)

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
          <TrainFront size={33} strokeWidth={2.3} />
          <span>Fog Mode</span>
        </div>
        {checking ? (
          <div className="auth-status" role="status">
            <span className="auth-spinner" aria-hidden="true" />
            Checking your session…
          </div>
        ) : (
          <>
            <h1>Welcome back</h1>
            <p className="auth-lead">
              Sign in to track your train connections and get warned before a fog delay costs you a
              change.
            </p>
            {error && (
              <p className="auth-error" role="alert">
                {error}
              </p>
            )}
            <button
              type="button"
              className="auth-btn"
              disabled={redirecting}
              onClick={() => {
                setRedirecting(true)
                void Promise.resolve().then(signIn).catch(() => {
                  setError('Could not open sign-in. Please try again.')
                  setRedirecting(false)
                })
              }}
            >
              <LogIn size={17} />
              {redirecting ? 'Opening sign-in…' : 'Continue to sign in'}
            </button>
            <p className="auth-hint">New here? You can create an account on the next screen.</p>
            <ul className="auth-points">
              <li>
                <Route />
                Track both trains of a connection in one place
              </li>
              <li>
                <Bell />
                Get alerts when a transfer turns risky
              </li>
              <li>
                <Clock />
                See fallback trains if you miss it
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
