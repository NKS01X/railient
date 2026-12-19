import { useEffect, useState, type ReactNode } from 'react'
import type { User } from 'oidc-client-ts'
import { apiClient, setAccessToken } from '../services/api'
import { authManager, restoreSession, signIn } from '../services/auth'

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
  return (
    <main className="wrap">
      <h1 className="text-3xl font-bold">Railient</h1>
      {user === undefined ? (
        <p role="status">Checking your session…</p>
      ) : (
        <>
          {error && <p className="my-3 text-red-800" role="alert">{error}</p>}
          <button
            type="button"
            className="mt-4 rounded-md bg-teal-700 px-4 py-2 font-semibold text-white"
            disabled={redirecting}
            onClick={() => {
              setRedirecting(true)
              void Promise.resolve().then(signIn).catch(() => {
                setError('Could not open sign-in. Please try again.')
                setRedirecting(false)
              })
            }}
          >
            Sign in or create an account
          </button>
        </>
      )}
    </main>
  )
}

export function AuthGate({ children }: { children: ReactNode }) {
  return apiClient.isMockMode() ? children : <AccountGate>{children}</AccountGate>
}
