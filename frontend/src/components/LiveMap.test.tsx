import type { ReactNode } from 'react'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('react-leaflet', () => {
  const Container = ({ children }: { children: ReactNode }) => <div>{children}</div>
  return {
    MapContainer: Container,
    Marker: Container,
    Popup: Container,
    TileLayer: () => null,
    useMap: () => ({ fitBounds: vi.fn(), setView: vi.fn() }),
  }
})

import LiveMap from './LiveMap'

describe('live map display labels', () => {
  afterEach(cleanup)

  it('uses clean rider and pickup names in marker popups', () => {
    render(<LiveMap
      riders={[{ id: 'rider-1', name: '[DEMO] Anna', status: 'BUSY', current_load_g: 1000, capacity_g: 10000, lat: 12.97, lng: 77.59 }]}
      pickups={[{ id: 'pickup-1', name: '[DEMO] Alpha Store', address: '1 Alpha Street', lat: 12.98, lng: 77.6 }]}
      orders={[]}
    />)

    expect(screen.getByText('Anna')).toBeTruthy()
    expect(screen.getByText(/Pickup.*Alpha Store/)).toBeTruthy()
    expect(document.body.textContent).not.toContain('[DEMO]')
  })
})
