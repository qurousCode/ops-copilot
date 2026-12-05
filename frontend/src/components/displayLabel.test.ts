import { describe, expect, it } from 'vitest'
import { displayLabel } from './displayLabel'

describe('displayLabel', () => {
  it('removes fixture prefixes from rider and pickup names without changing clean names', () => {
    expect(displayLabel('[DEMO] Anna')).toBe('Anna')
    expect(displayLabel('[DEMO] Alpha Store')).toBe('Alpha Store')
    expect(displayLabel('[DEMO] Beta Warehouse')).toBe('Beta Warehouse')
    expect(displayLabel('[DEMO] Gamma Depot')).toBe('Gamma Depot')
    expect(displayLabel('Carla')).toBe('Carla')
  })
})
