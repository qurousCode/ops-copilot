import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import OrderManagement, { type ManagedOrder } from './OrderManagement'

const order: ManagedOrder = {
  id: 'order-12345678', pickup_location_id: 'pickup-1', customer_name: 'Riya Das', raw_address: 'Park Lane',
  latitude: 12.98, longitude: 77.6, weight_g: 900, priority: 'NORMAL', status: 'ASSIGNED',
  assigned_rider_id: 'rider-1', ocr_status: 'NOT_PROCESSED',
  created_at: '2026-10-05T10:00:00Z', updated_at: '2026-10-05T10:00:00Z',
}
const details = {
  order, pickup_location: { id: 'pickup-1', name: 'Central Depot', address: 'Main Road' },
  assigned_rider: { id: 'rider-1', name: 'Anna Example', status: 'BUSY', current_load_g: 900, capacity_g: 5000, remaining_capacity_g: 4100 },
  assignment_reason: 'Lowest eligible route score.', routing_distances: { rider_to_pickup_km: 1.2, pickup_to_delivery_km: 3.4 }, audit_history: [],
}
const riders = [{ id: 'rider-1', name: 'Anna Example', status: 'BUSY', current_load_g: 900, capacity_g: 5000 }]
const pickups = [details.pickup_location, { id: 'pickup-2', name: 'West Store', address: 'West Road' }]
const openDisruptions = [{ id: 'disruption-1', rider_id: 'rider-1', status: 'OPEN' }]

function response(body: unknown, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

function setup(fetchMock: ReturnType<typeof vi.fn>, reloadKey = 1, onRequestReassignment = vi.fn()) {
  vi.stubGlobal('fetch', fetchMock)
  return render(<OrderManagement riders={riders} pickups={pickups} openDisruptions={openDisruptions}
    reloadKey={reloadKey} onOrdersChange={vi.fn()} onOrderSaved={vi.fn()} onRequestReassignment={onRequestReassignment} />)
}

describe('dispatcher order management', () => {
  beforeEach(() => vi.useRealTimers())
  afterEach(() => { cleanup(); vi.unstubAllGlobals() })

  it('combines server filters, sorting and pagination and clears filters', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost')
      if (url.pathname.endsWith('/orders')) return response({ items: [order], total: 1, limit: 25, offset: 0 })
      throw new Error(`Unexpected request: ${url}`)
    })
    setup(fetchMock)
    await screen.findByText('Riya Das')
    fireEvent.change(screen.getByLabelText('Search orders'), { target: { value: 'Park' } })
    fireEvent.click(screen.getByRole('button', { name: 'Filter by rider' }))
    fireEvent.click(screen.getByRole('option', { name: 'Anna Example' }))
    fireEvent.click(screen.getByRole('button', { name: 'Filter by order status' }))
    fireEvent.click(screen.getByRole('option', { name: 'Assigned' }))
    fireEvent.change(screen.getByLabelText('Minimum weight in grams'), { target: { value: '500' } })
    fireEvent.change(screen.getByLabelText('Maximum weight in grams'), { target: { value: '1000' } })
    fireEvent.click(screen.getByRole('button', { name: 'Filter by priority' }))
    fireEvent.click(screen.getByRole('option', { name: 'Normal' }))
    fireEvent.click(screen.getByRole('button', { name: 'Filter by pickup source' }))
    fireEvent.click(screen.getByRole('option', { name: 'Central Depot' }))
    fireEvent.click(screen.getByRole('button', { name: 'Filter by assignment' }))
    fireEvent.click(screen.getByRole('option', { name: 'Has rider' }))
    fireEvent.click(screen.getByRole('button', { name: 'Sort orders' }))
    fireEvent.click(screen.getByRole('option', { name: 'Heaviest first' }))
    await waitFor(() => {
      const calls = fetchMock.mock.calls.map(([url]) => new URL(String(url), 'http://localhost'))
      expect(calls.some(params => params.pathname.endsWith('/orders') && params.searchParams.get('q') === 'Park'
        && params.searchParams.get('rider_id') === 'rider-1' && params.searchParams.get('status') === 'ASSIGNED'
        && params.searchParams.get('min_weight_g') === '500' && params.searchParams.get('max_weight_g') === '1000'
        && params.searchParams.get('priority') === 'NORMAL' && params.searchParams.get('pickup_location_id') === 'pickup-1'
        && params.searchParams.get('assignment_state') === 'ASSIGNED' && params.searchParams.get('sort_by') === 'weight_high')).toBe(true)
    })
    const callsBeforeClear = fetchMock.mock.calls.length
    fireEvent.click(screen.getByRole('button', { name: 'Clear all' }))
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(callsBeforeClear))
    const lastUrl = new URL(String(fetchMock.mock.calls[fetchMock.mock.calls.length - 1]?.[0]), 'http://localhost')
    expect(lastUrl.searchParams.has('q')).toBe(false)
  })

  it('opens existing order details and saves only the editable fields', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost')
      if (url.pathname.endsWith('/orders') && init?.method !== 'PATCH') return response({ items: [order], total: 1, limit: 25, offset: 0 })
      if (url.pathname.endsWith('/details')) return response(details)
      if (url.pathname.endsWith('/orders/order-12345678') && init?.method === 'PATCH') return response({ ...order, weight_g: 1200 })
      throw new Error(`Unexpected request: ${url} (${init?.method || 'GET'})`)
    })
    setup(fetchMock)
    await screen.findByText('Riya Das')
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await screen.findByRole('heading', { name: 'Edit order' })
    fireEvent.change(screen.getByLabelText('Weight (grams)'), { target: { value: '1200' } })
    fireEvent.click(screen.getByRole('button', { name: 'Edit pickup source' }))
    fireEvent.click(screen.getByRole('option', { name: 'West Store' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await screen.findByText('Order changes saved and recorded in the audit trail.')
    const patchCall = fetchMock.mock.calls.find(([url, init]) => String(url).endsWith('/orders/order-12345678') && init?.method === 'PATCH')
    expect(patchCall).toBeTruthy()
    const payload = JSON.parse(String(patchCall?.[1]?.body))
    expect(payload.weight_g).toBe(1200)
    expect(payload.pickup_location_id).toBe('pickup-2')
    expect(payload.expected_updated_at).toBe(order.updated_at)
    expect(payload.status).toBeUndefined()
    expect(payload.assigned_rider_id).toBeUndefined()
  })

  it('keeps the edit open and reports a stale update conflict', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://localhost')
      if (url.pathname.endsWith('/orders') && init?.method !== 'PATCH') return response({ items: [order], total: 1, limit: 25, offset: 0 })
      if (url.pathname.endsWith('/details')) return response(details)
      if (init?.method === 'PATCH') return response({ error: { message: 'This order changed after you opened it. Reload the latest order before saving.' } }, 409)
      throw new Error(`Unexpected request: ${url}`)
    })
    setup(fetchMock)
    await screen.findByText('Riya Das')
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await screen.findByRole('heading', { name: 'Edit order' })
    fireEvent.change(screen.getByLabelText('Weight (grams)'), { target: { value: '1200' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect((await screen.findByRole('alert')).textContent).toContain('Reload the latest order before saving.')
    expect(screen.getByRole('heading', { name: 'Edit order' })).toBeTruthy()
  })

  it('hands a rider order to the open disruption proposal workflow', async () => {
    const onRequest = vi.fn()
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost')
      if (url.pathname.endsWith('/orders')) return response({ items: [order], total: 1, limit: 25, offset: 0 })
      throw new Error(`Unexpected request: ${url}`)
    })
    setup(fetchMock, 1, onRequest)
    await screen.findByText('Riya Das')
    fireEvent.click(screen.getByRole('button', { name: 'Request reassignment' }))
    expect(onRequest).toHaveBeenCalledWith(order, 'disruption-1')
  })

  it('reloads the current filtered list after an SSE refresh signal', async () => {
    const fetchMock = vi.fn(async () => response({ items: [order], total: 1, limit: 25, offset: 0 }))
    const view = setup(fetchMock, 1)
    await screen.findByText('Riya Das')
    const initialCalls = fetchMock.mock.calls.length
    view.rerender(<OrderManagement riders={riders} pickups={pickups} openDisruptions={openDisruptions}
      reloadKey={2} onOrdersChange={vi.fn()} onOrderSaved={vi.fn()} onRequestReassignment={vi.fn()} />)
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(initialCalls))
  })
})
