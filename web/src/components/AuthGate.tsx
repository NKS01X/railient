import { useEffect, useState, type ReactNode } from 'react'
import type { User } from 'oidc-client-ts'
import { ArrowRight, ArrowRightLeft, Bell, Clock3 } from 'lucide-react'
import { Brand } from './layout/Brand'
import { Scenery } from './layout/Scenery'
import { ThemeButton } from './layout/ThemeButton'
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
    <div className="auth-shell">
      <header className="mast">
        <div className="wrap">
          <Brand />
          <ThemeButton />
        </div>
      </header>
      <main className="wrap">
        <section className="welcome" aria-label="Sign in">
          <Scenery />
          <div className="welcome-copy">
            <h1>Track your connection</h1>
            <p className="auth-lead">
              See how much time you’ll have to change trains, even when the first one runs late.
            </p>
            {error && <p className="error-message" role="alert">{error}</p>}
            {checking ? (
              <p role="status">Checking your session…</p>
            ) : (
              <div className="auth-actions">
                <button
                  type="button"
                  className="primary"
                  disabled={!!redirecting}
                  onClick={() => void startAuth('login')}
                >
                  {redirecting === 'login' ? 'Opening sign-in…' : 'Sign in'}
                  <ArrowRight size={18} />
                </button>
                <button
                  type="button"
                  className="secondary"
                  disabled={!!redirecting}
                  onClick={() => void startAuth('signup')}
                >
                  {redirecting === 'signup' ? 'Opening signup…' : 'Create account'}
                </button>
              </div>
            )}
          </div>
        </section>
        <ul className="auth-points">
          <li>
            <Clock3 />
            <h2>Plan your transfer</h2>
            Compare arrival, walking and departure times at your interchange.
          </li>
          <li>
            <Bell />
            <h2>Get delay alerts</h2>
            Know when a delay or platform change puts your connection at risk.
          </li>
          <li>
            <ArrowRightLeft />
            <h2>Find another train</h2>
            See backup options ranked by how likely you are to catch them.
          </li>
        </ul>
      </main>
    </div>
  )
}

export function AuthGate({ children }: { children: ReactNode }) {
  return apiClient.isMockMode() ? children : <AccountGate>{children}</AccountGate>
}
