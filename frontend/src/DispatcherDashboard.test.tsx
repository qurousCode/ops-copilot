import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import App from './App'

vi.mock('./components/LiveMap', () => ({ default: () => <div aria-label="Live map" /> }))

const riderIds = ['rider-anna', 'rider-ben', 'rider-carla', 'rider-derek']
const riders = ['Anna', 'Ben', 'Carla', 'Derek'].map((name, index) => ({
  id: riderIds[index], name: `[DEMO] ${name}`, status: index === 1 ? 'AVAILABLE' : 'BUSY',
  current_load_g: 1000, capacity_g: 10000, lat: 12.97 + index / 100, lng: 77.59 + index / 100,
}))
const pickups = [
  { id: 'pickup-alpha', name: '[DEMO] Alpha Store', address: '1 Alpha Street', lat: 12.9716, lng: 77.5946 },
  { id: 'pickup-beta', name: '[DEMO] Beta Warehouse', address: '55 Beta Road', lat: 12.9784, lng: 77.6408 },
  { id: 'pickup-gamma', name: '[DEMO] Gamma Depot', address: '100 Gamma Avenue', lat: 12.9352, lng: 77.6245 },
]
const order = {
  id: 'order-00000001', pickup_location_id: 'pickup-alpha', customer_name: 'Riya Das', raw_address: 'Park Lane',
  latitude: 12.98, longitude: 77.6, weight_g: 900, priority: 'NORMAL', status: 'ASSIGNED',
  assigned_rider_id: riderIds[0], ocr_status: 'NOT_PROCESSED', created_at: '2026-10-05T10:00:00Z', updated_at: '2026-10-05T10:00:00Z',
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

describe('dispatcher dashboard demo controls and display names', () => {
  afterEach(() => {
    cleanup()
    vi.unstubAllGlobals()
    window.history.replaceState({}, '', '/')
  })

  function renderDashboard() {
    window.history.replaceState({}, '', '/')
    vi.stubGlobal('EventSource', FakeEventSource)
    const requests: Array<{ path: string; method: string }> = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost')
      const method = init?.method || 'GET'
      requests.push({ path: url.pathname, method })
      if (url.pathname.endsWith('/auth/me')) return response({ id: 'dispatcher-1', username: 'dispatch', name: 'Dispatcher', role: 'DISPATCHER', rider_id: null })
      if (url.pathname.endsWith('/dashboard')) return response({ riders, pickup_locations: pickups, orders: [], recent_audit: [], system_health: {} })
      if (url.pathname.endsWith('/proposals')) return response({ items: [{
        id: 'proposal-1', status: 'PENDING', source_rider_id: riderIds[0], disruption_id: 'disruption-1',
        affected_orders: [order.id], proposed_changes: [{ order_id: order.id, from_rider_id: riderIds[0], to_rider_id: riderIds[1], reasoning: null }],
        reasoning: 'Move this order to the available rider.', warnings: [], confidence: 0.9,
      }] })
      if (url.pathname.endsWith('/disruptions')) return response([])
      if (url.pathname.endsWith('/health')) return response({ status: 'ok', database: 'ok', ocr: 'ready', llm: 'ready', demo_mode: true })
      if (url.pathname.endsWith('/orders')) return response({ items: [order], total: 1, limit: 25, offset: 0 })
      if (url.pathname.endsWith('/demo/reset')) return response({ status: 'reset', riders: 4, pickup_locations: 3, orders: 24 })
      if (url.pathname.endsWith('/demo/failure/ocr')) return response({ status: 'ok', mock_failure: 'ocr' })
      if (url.pathname.endsWith('/demo/failure/llm')) return response({ status: 'ok', mock_failure: 'llm' })
      throw new Error(`Unexpected request: ${method} ${url.pathname}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<App />)
    return requests
  }

  it('renders all three top-level controls and calls their existing backend endpoints', async () => {
    const requests = renderDashboard()
    const user = userEvent.setup()

    await user.click(await screen.findByRole('button', { name: 'RESET WORKSPACE' }))
    await screen.findByText(/Workspace reset complete: 4 riders, 3 pickups, 24 orders/)
    expect(requests).toContainEqual({ path: '/api/v1/demo/reset', method: 'POST' })

    await user.click(screen.getByRole('button', { name: 'TRIGGER OCR FAILURE' }))
    await screen.findByText(/One-time OCR failure armed for the next eligible OCR operation/)
    expect(requests).toContainEqual({ path: '/api/v1/demo/failure/ocr', method: 'POST' })

    await user.click(screen.getByRole('button', { name: 'TRIGGER PROPOSAL FAILURE' }))
    await screen.findByText(/One-time proposal failure armed for the next reassignment proposal generation/)
    expect(requests).toContainEqual({ path: '/api/v1/demo/failure/llm', method: 'POST' })
  })

  it('shows clean names in the dashboard, order filters, pickup filters, and proposal reassignment menu', async () => {
    renderDashboard()
    await screen.findByText('Riya Das')
    const user = userEvent.setup()

    for (const name of ['Anna', 'Ben', 'Carla', 'Derek']) expect(screen.getAllByText(name).length).toBeGreaterThan(0)
    expect(screen.getByText(/Alpha Store/)).toBeTruthy()
    expect(document.body.textContent).toContain('Current rider: Anna')
    expect(screen.getByRole('button', { name: /Replacement rider for order-00000001/ }).textContent).toContain('Ben')

    await user.click(screen.getByRole('button', { name: 'Filter by rider' }))
    expect(screen.getByRole('option', { name: 'Anna' })).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Filter by pickup source' }))
    expect(screen.getByRole('option', { name: 'Alpha Store' })).toBeTruthy()
    await user.click(screen.getByRole('button', { name: /Replacement rider for order-00000001/ }))
    expect(screen.getByRole('option', { name: /Ben/ })).toBeTruthy()
    expect(document.body.textContent).not.toContain('[DEMO]')

    await waitFor(() => expect(screen.getByRole('heading', { name: 'Audit timeline' })).toBeTruthy())
  })
})
