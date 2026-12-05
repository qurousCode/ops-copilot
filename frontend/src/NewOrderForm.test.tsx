import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import NewOrderForm from './NewOrderForm'

const pickup = { id: 'pickup-1', name: 'Alpha Store', address: '1 Alpha Street', lat: 12.97, lng: 77.59 }
const candidate = {
  rider_id: 'rider-1', rider_name: 'Anna', rider_status: 'BUSY', score: 1.25,
  pickup_distance_km: 0.4, delivery_distance_km: 2.2, active_order_count: 1,
  capacity_utilization_after: 0.4, explanation: 'BUSY and capacity-feasible; 0.40 km to pickup.',
}
const preview = {
  assigned: true, recommended_rider_id: 'rider-1', recommended_rider_name: 'Anna',
  explanation: 'Selected Anna by the lowest deterministic score.', candidates: [candidate], rejected: [],
}

function response(body: unknown, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('new dispatcher order form', () => {
  it('previews eligible riders and submits the validated intake with an idempotency key', async () => {
    const created = {
      order: { id: 'order-123456', status: 'ASSIGNED', customer_name: 'Riya' },
      assignment: { ...preview, selected_rider_id: 'rider-1', selected_rider_name: 'Anna', selection_method: 'automatic' },
      replayed: false,
    }
    const fetchMock = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
      void options
      const url = String(input)
      if (url.endsWith('/orders/assignment-preview')) return response(preview)
      if (url.endsWith('/orders/intake')) return response(created, 201)
      throw new Error(`Unexpected request: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    const onCreated = vi.fn()
    render(<NewOrderForm pickups={[pickup]} onClose={vi.fn()} onCreated={onCreated} />)
    const user = userEvent.setup()

    await user.type(screen.getByLabelText('Customer name'), 'Riya')
    await user.type(screen.getByLabelText('Delivery address'), '22 Example Road')
    await user.click(screen.getByRole('button', { name: 'Pickup source' }))
    await user.click(screen.getByRole('option', { name: /Alpha Store/ }))
    await user.type(screen.getByLabelText('Package weight (grams)'), '700')
    fireEvent.change(screen.getByLabelText('Delivery latitude'), { target: { value: '12.98' } })
    fireEvent.change(screen.getByLabelText('Delivery longitude'), { target: { value: '77.60' } })

    expect(await screen.findByText('Auto selected: Anna')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Create order' }))

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(created))
    const intakeCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/orders/intake'))
    expect(intakeCall).toBeTruthy()
    const options = intakeCall?.[1] as RequestInit
    expect((options.headers as Record<string, string>)['Idempotency-Key']).toMatch(/^[0-9a-f-]{36}$/i)
    expect(JSON.parse(String(options.body))).toMatchObject({
      customer_name: 'Riya', raw_address: '22 Example Road', pickup_location_id: 'pickup-1',
      weight_g: 700, priority: 'NORMAL', latitude: 12.98, longitude: 77.6,
      selected_rider_id: null,
    })
  })

  it('explains that an order without verified coordinates remains unplaced', async () => {
    const created = {
      order: { id: 'order-654321', status: 'UNPLACED', customer_name: 'Sam' },
      assignment: { assigned: false, explanation: 'Delivery coordinates are not verified.', candidates: [], rejected: [], selection_method: 'automatic' },
      replayed: false,
    }
    const fetchMock = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
      void options
      if (String(input).endsWith('/orders/intake')) return response(created, 201)
      throw new Error(`Unexpected request: ${String(input)}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    const onCreated = vi.fn()
    render(<NewOrderForm pickups={[pickup]} onClose={vi.fn()} onCreated={onCreated} />)
    const user = userEvent.setup()
    await user.type(screen.getByLabelText('Customer name'), 'Sam')
    await user.type(screen.getByLabelText('Delivery address'), 'Address awaiting verification')
    await user.click(screen.getByRole('button', { name: 'Pickup source' }))
    await user.click(screen.getByRole('option', { name: /Alpha Store/ }))
    await user.type(screen.getByLabelText('Package weight (grams)'), '300')
    expect(screen.getByText(/Without verified coordinates the order stays UNPLACED/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Create order' }))
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(created))
    const options = fetchMock.mock.calls[0][1] ?? {}
    expect(JSON.parse(String(options.body))).toMatchObject({ latitude: null, longitude: null })
  })
})
