import { useCallback, useEffect, useState, type FormEvent } from 'react'
import DispatcherDashboard from './DispatcherDashboard'
import RiderDashboard from './pages/RiderDashboard'
import { API } from './api'

export type Identity = {
  id: string
  username: string
  name: string
  role: 'DISPATCHER' | 'RIDER'
  rider_id: string | null
}

type AuthState = 'checking' | 'signed-in' | 'signed-out'

async function jsonResponse<T>(response: Response): Promise<T> {
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data.error?.message || data.detail || `Request failed (${response.status})`)
  return data as T
}

function LoadingScreen({ label }: { label: string }) {
  return <main className="auth-loading"><span className="login-spinner" aria-hidden="true" /><p>{label}</p></main>
}

function LoginPage({ onLogin }: { onLogin: (identity: Identity) => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const normalizedUsername = username.trim()
    if (!normalizedUsername || !password) {
      setError('Enter your username and password to continue.')
      return
    }
    setSubmitting(true)
    setError('')
    try {
      const response = await fetch(`${API}/auth/login`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: normalizedUsername, password }),
      })
      onLogin(await jsonResponse<Identity>(response))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Unable to sign in. Please try again.')
    } finally {
      setSubmitting(false)
    }
  }

  return <main className="login-page">
    <section className="login-card" aria-labelledby="login-title">
      <div className="login-mark" aria-hidden="true">OC</div>
      <p className="eyebrow">OPS COPILOT / OPERATIONS</p>
      <h1 id="login-title">Welcome back</h1>
      <p className="login-intro">Sign in to continue to your delivery operations workspace.</p>
      <form onSubmit={event => void submit(event)} noValidate>
        <label htmlFor="login-username">Username</label>
        <input id="login-username" name="username" autoComplete="username" autoCapitalize="none" required maxLength={200} value={username} onChange={event => setUsername(event.target.value)} placeholder="Your username" />
        <label htmlFor="login-password">Password</label>
        <div className="password-field">
          <input id="login-password" name="password" type={showPassword ? 'text' : 'password'} autoComplete="current-password" required value={password} onChange={event => setPassword(event.target.value)} placeholder="Your password" />
          <button type="button" className="password-toggle" aria-label={showPassword ? 'Hide password' : 'Show password'} onClick={() => setShowPassword(value => !value)}>{showPassword ? 'Hide' : 'Show'}</button>
        </div>
        {error && <p className="login-error" role="alert">{error}</p>}
        <button type="submit" className="primary login-submit" disabled={submitting}>
          {submitting && <span className="button-spinner" aria-hidden="true" />}
          {submitting ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
      <p className="login-footnote">Use the account provided by your operations administrator.</p>
    </section>
    <p className="login-caption">Reliable dispatch. Clear delivery status.</p>
  </main>
}

export default function App() {
  const [path, setPath] = useState(window.location.pathname)
  const [identity, setIdentity] = useState<Identity | null>(null)
  const [authState, setAuthState] = useState<AuthState>('checking')

  const navigate = useCallback((nextPath: string) => {
    if (window.location.pathname !== nextPath) window.history.pushState({}, '', nextPath)
    setPath(nextPath)
  }, [])

  useEffect(() => {
    const updatePath = () => setPath(window.location.pathname)
    window.addEventListener('popstate', updatePath)
    return () => window.removeEventListener('popstate', updatePath)
  }, [])

  useEffect(() => {
    let active = true
    fetch(`${API}/auth/me`, { credentials: 'include' })
      .then(jsonResponse<Identity>)
      .then(current => { if (active) { setIdentity(current); setAuthState('signed-in') } })
      .catch(() => { if (active) { setIdentity(null); setAuthState('signed-out') } })
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (authState === 'checking') return
    if (authState === 'signed-out' && path !== '/login') navigate('/login')
    if (authState === 'signed-in' && path === '/login') {
      navigate(identity?.role === 'RIDER' ? '/dashboard' : '/')
    }
    if (authState === 'signed-in' && identity?.role === 'RIDER' && path !== '/dashboard') navigate('/dashboard')
    if (authState === 'signed-in' && identity?.role === 'DISPATCHER' && path === '/dashboard') navigate('/')
  }, [authState, identity, navigate, path])

  const signOut = useCallback(async () => {
    try { await fetch(`${API}/auth/logout`, { method: 'POST', credentials: 'include' }) }
    catch { /* Clear the signed-in UI even when the network cannot reach the API. */ }
    setIdentity(null)
    setAuthState('signed-out')
    navigate('/login')
  }, [navigate])

  if (authState === 'checking') return <LoadingScreen label="Checking your session…" />
  if (path === '/login') {
    if (authState === 'signed-in') return <LoadingScreen label="Opening your workspace…" />
    return <LoginPage onLogin={user => { setIdentity(user); setAuthState('signed-in'); navigate(user.role === 'RIDER' ? '/dashboard' : '/') }} />
  }
  if (authState !== 'signed-in' || !identity) return <LoadingScreen label="Opening sign in…" />
  if (identity.role === 'RIDER') {
    if (path !== '/dashboard') return <LoadingScreen label="Opening your rider dashboard…" />
    return <RiderDashboard identity={identity} onLogout={() => void signOut()} />
  }
  if (path === '/dashboard') return <LoadingScreen label="Opening dispatcher overview…" />
  return <DispatcherDashboard onLogout={() => void signOut()} />
}
