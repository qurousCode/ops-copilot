import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import App from './App'

vi.mock('./components/LiveMap', () => ({ default: () => <div aria-label="Live map" /> }))

const rider = {
  id: 'rider-1', username: 'anna', name: 'Anna Rider', role: 'RIDER' as const, rider_id: 'rider-1',
}
const riderDashboard = {
  rider: { id: 'rider-1', name: 'Anna Rider', status: 'AVAILABLE', current_load_g: 0, capacity_g: 10000, remaining_capacity_g: 10000, lat: 12.97, lng: 77.59 },
  active_orders: [], order_history: [], pickup_locations: [],
}

function response(body: unknown, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

class FakeEventSource {
  onopen: (() => void) | null = null
  onerror: (() => void) | null = null
  addEventListener() {}
  close() {}
}

describe('authentication flow', () => {
  beforeEach(() => {
    window.history.replaceState({}, '', '/')
    vi.stubGlobal('EventSource', FakeEventSource)
  })

  afterEach(() => {
    cleanup()
    vi.unstubAllGlobals()
  })

  it('renders a login form and explains invalid credentials', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return response({ detail: 'Authentication required.' }, 401)
      if (url.endsWith('/auth/login')) return response({ error: { message: 'Invalid username or password.' } }, 401)
      throw new Error(`Unexpected request: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)

    await screen.findByRole('heading', { name: 'Welcome back' })
    expect(screen.getByLabelText('Username')).toBeTruthy()
    expect(screen.getByLabelText('Password')).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Username'), 'anna')
    await userEvent.type(screen.getByLabelText('Password'), 'wrong-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect((await screen.findByRole('alert')).textContent).toContain('Invalid username or password.')
  })

  it('redirects an unauthenticated dashboard visit to login', async () => {
    window.history.replaceState({}, '', '/dashboard')
    vi.stubGlobal('fetch', vi.fn(async () => response({ detail: 'Authentication required.' }, 401)))
    render(<App />)
    await screen.findByRole('heading', { name: 'Welcome back' })
    expect(window.location.pathname).toBe('/login')
  })

  it('logs in, opens the rider dashboard, and logs out back to login', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return response({ detail: 'Authentication required.' }, 401)
      if (url.endsWith('/auth/login')) return response(rider)
      if (url.endsWith('/rider/me/dashboard')) return response(riderDashboard)
      if (url.endsWith('/auth/logout')) return response(null, 204)
      throw new Error(`Unexpected request: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)
    await screen.findByRole('heading', { name: 'Welcome back' })
    await userEvent.type(screen.getByLabelText('Username'), 'anna')
    await userEvent.type(screen.getByLabelText('Password'), 'correct-horse-battery')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    await screen.findByRole('heading', { name: 'My Deliveries' })
    expect(window.location.pathname).toBe('/dashboard')
    expect(screen.getByText('You’re all caught up.')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Log Out' }))
    await screen.findByRole('heading', { name: 'Welcome back' })
    await waitFor(() => expect(window.location.pathname).toBe('/login'))
  })

  it('shows and hides the entered password', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => response({ detail: 'Authentication required.' }, 401)))
    render(<App />)
    await screen.findByRole('heading', { name: 'Welcome back' })
    const password = screen.getByLabelText('Password') as HTMLInputElement
    expect(password.type).toBe('password')
    fireEvent.click(screen.getByRole('button', { name: 'Show password' }))
    expect(password.type).toBe('text')
  })
})
