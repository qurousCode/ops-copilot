import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import RiderDashboard from './pages/RiderDashboard'

vi.mock('./components/LiveMap', () => ({ default: () => <div aria-label="Live map" /> }))

const rider = {
  id: 'rider-1', name: 'Anna Rider', status: 'BUSY', current_load_g: 700, capacity_g: 10000,
  remaining_capacity_g: 9300, lat: 12.97, lng: 77.59,
}
const pickup = { id: 'pickup-1', name: 'Alpha Store', address: '1 Alpha Street', lat: 12.97, lng: 77.59, created_at: '2026-10-01T00:00:00Z' }
const activeOrder = {
  id: 'order-123456', pickup_location: pickup, customer_name: 'Riya', raw_address: '22 Example Road',
  structured_address: null, latitude: 12.98, longitude: 77.6, weight_g: 700, priority: 'NORMAL',
  status: 'IN_TRANSIT', assigned_rider_id: 'rider-1', completed_by_rider_id: null,
  created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', delivered_at: null,
}
const identity = { id: 'user-1', username: 'anna', name: 'Anna Rider', role: 'RIDER' as const, rider_id: 'rider-1' }

function response(body: unknown, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

class FakeEventSource {
  onopen: (() => void) | null = null
  onerror: (() => void) | null = null
  addEventListener() {}
  close() {}
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('rider delivery completion', () => {
  it('confirms delivery, removes it from active work, updates capacity, and keeps history', async () => {
    const dashboardState = {
      rider, active_orders: [activeOrder], order_history: [], pickup_locations: [pickup],
    }
    const fetchMock = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
      void options
      const url = String(input)
      if (url.endsWith('/rider/me/dashboard')) return response(dashboardState)
      if (url.endsWith(`/rider/me/orders/${activeOrder.id}/status`)) {
        Object.assign(dashboardState, {
          rider: { ...rider, current_load_g: 0, remaining_capacity_g: rider.capacity_g },
          active_orders: [],
          order_history: [{ ...activeOrder, status: 'DELIVERED', delivered_at: '2026-10-06T10:30:00Z', updated_at: '2026-10-06T10:30:00Z' }],
        })
        return response({
          ...activeOrder, status: 'DELIVERED', completed_by_rider_id: 'rider-1',
          delivered_at: '2026-10-06T10:30:00Z', rider: dashboardState.rider,
        })
      }
      throw new Error(`Unexpected request: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    vi.stubGlobal('EventSource', FakeEventSource)
    render(<RiderDashboard identity={identity} onLogout={vi.fn()} />)
    const user = userEvent.setup()

    await user.click(await screen.findByRole('button', { name: 'Mark as Delivered' }))
    expect(await screen.findByRole('alertdialog')).toBeTruthy()
    expect(screen.getByText(/Mark order #123456 as delivered\?/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.getByText('22 Example Road')).toBeTruthy()

    await user.click(screen.getByRole('button', { name: 'Mark as Delivered' }))
    await user.click(screen.getByRole('button', { name: 'Mark Delivered' }))

    expect(await screen.findByText(/marked delivered and moved to your history/)).toBeTruthy()
    expect(screen.getByText('You’re all caught up.')).toBeTruthy()
    expect(screen.getByText('0 / 10,000 g')).toBeTruthy()
    expect(screen.getByText('DELIVERED')).toBeTruthy()
    expect(screen.getByText(new Date('2026-10-06T10:30:00Z').toLocaleString())).toBeTruthy()
    const statusCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith(`/rider/me/orders/${activeOrder.id}/status`))
    expect(statusCall).toBeTruthy()
    expect(JSON.parse(String((statusCall?.[1] as RequestInit).body))).toEqual({ status: 'DELIVERED' })
  })
})
