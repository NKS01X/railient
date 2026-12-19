import { UserManager, WebStorageStateStore, type User } from 'oidc-client-ts'

const issuer = import.meta.env.VITE_COGNITO_ISSUER
const clientId = import.meta.env.VITE_COGNITO_CLIENT_ID
const domain = import.meta.env.VITE_COGNITO_DOMAIN
const scope = import.meta.env.VITE_COGNITO_SCOPE
const callbackPath = '/auth/callback'

let manager: UserManager | undefined
let initialization: Promise<User | null> | undefined

export function authManager(): UserManager {
  if (!manager) {
    if (!issuer || !clientId || !domain || !scope) {
      throw new Error('Sign-in is not configured.')
    }
    manager = new UserManager({
      authority: issuer,
      client_id: clientId,
      redirect_uri: window.location.origin + callbackPath,
      response_type: 'code',
      scope: `openid ${scope}`,
      automaticSilentRenew: true,
      monitorSession: false,
      loadUserInfo: false,
      userStore: new WebStorageStateStore({ store: window.sessionStorage }),
      stateStore: new WebStorageStateStore({ store: window.sessionStorage }),
    })
  }
  return manager
}

export function restoreSession(): Promise<User | null> {
  return initialization ??= initializeSession()
}

async function initializeSession(): Promise<User | null> {
  const auth = authManager()
  if (window.location.pathname === callbackPath) {
    try {
      return await auth.signinRedirectCallback()
    } finally {
      window.history.replaceState(null, '', '/')
    }
  }

  const user = await auth.getUser()
  if (user?.expired) {
    try {
      return user.refresh_token ? await auth.signinSilent() : null
    } catch {
      await auth.removeUser()
      return null
    }
  }
  return user
}

export function signIn() {
  return authManager().signinRedirect()
}

export function signUp() {
  // Cognito's /signup accepts the same authorization parameters as /login.
  // Share the state store so the normal callback can complete the PKCE flow.
  const signup = new UserManager({
    ...authManager().settings,
    automaticSilentRenew: false,
    metadataSeed: { authorization_endpoint: new URL('/signup', domain).href },
  })
  return signup.signinRedirect()
}

export async function signOut() {
  const auth = authManager()
  auth.stopSilentRenew()
  try {
    // Revoke the refresh token. Already-issued access tokens retain their short expiry.
    await auth.revokeTokens(['refresh_token'])
  } finally {
    await auth.removeUser()
    const url = new URL('/logout', domain)
    url.searchParams.set('client_id', clientId)
    url.searchParams.set('logout_uri', window.location.origin + '/')
    window.location.assign(url.href)
  }
}
