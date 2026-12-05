import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import ReassignmentRationale, { type ReassignmentReasoning } from './ReassignmentRationale'

const rationale: ReassignmentReasoning = {
  summary: 'Ben ranked first by the backend routing score.',
  decision_source: 'system_recommendation',
  selected_rider_id: 'ben',
  selected_rider_name: 'Ben',
  rider_status: 'AVAILABLE',
  order_weight_g: 1000,
  current_load_g: 500,
  capacity_g: 10000,
  remaining_capacity_g: 9500,
  capacity_utilization_after: 0.15,
  pickup_distance_km: 1.2,
  delivery_distance_km: null,
  active_order_count: 1,
  priority: 'NORMAL',
  priority_distance_factor: 1,
  priority_capacity_factor: 1,
  priority_workload_factor: 1,
  priority_bonus: 1,
  routing_score: 0.625,
  score_direction: 'lower_is_better',
  score_components: {
    pickup_distance: 1.2,
    delivery_distance: null,
    capacity_utilization: 0.075,
    active_workload: 0.35,
    priority_adjustment: -1,
  },
  score_coefficients: {
    pickup_distance: 1,
    delivery_distance: 1,
    capacity_utilization: 0.5,
    active_workload: 0.35,
  },
  rank: 1,
  feasible_candidate_count: 2,
  selection_basis: 'Lowest routing score among feasible candidates; equal scores are resolved by rider ID.',
  other_feasible_candidates: [{ rider_id: 'carla', rider_name: 'Carla', rider_status: 'BUSY', routing_score: 2, rank: 2, remaining_capacity_g: 8000 }],
  excluded_candidates: [{ rider_id: 'derek', rider_name: 'Derek', rider_status: 'BUSY', reason: 'capacity insufficient (remaining=0g, need=1000g)' }],
}

describe('reassignment rationale', () => {
  afterEach(cleanup)

  it('toggles the full per-order math and candidate evidence on and off', () => {
    render(<ReassignmentRationale reasoning={rationale} selectedRiderName="Ben" />)
    const toggle = screen.getByRole('button', { name: /show reasoning/i })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByText('WHY BEN?')).toBeNull()
    fireEvent.click(toggle)
    expect(screen.getByRole('button', { name: /hide reasoning/i }).getAttribute('aria-expanded')).toBe('true')
    expect(screen.getByText('WHY BEN?')).toBeTruthy()
    expect(screen.getByText(/Ben ranked first/)).toBeTruthy()
    expect(screen.getByText(/lower is better/)).toBeTruthy()
    expect(screen.getByText(/omitted; destination coordinates are unverified/)).toBeTruthy()
    expect(screen.getByText(/1\.200000 \+ 0\.075000 \+ 0\.350000 − 1\.000000 =/)).toBeTruthy()
    expect(screen.getByText(/\(500 \+ 1000\) ÷ 10000 × 0\.500000 × 1\.0 = 0\.075000/)).toBeTruthy()
    fireEvent.click(screen.getByText('View candidate comparison and exclusions'))
    expect(screen.getByText(/Omitted: no verified delivery leg/)).toBeTruthy()
    expect(screen.getByText(/Derek \(BUSY\)/)).toBeTruthy()
    expect(screen.getByText(/Carla \(BUSY\)/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /hide reasoning/i }))
    expect(screen.queryByText('WHY BEN?')).toBeNull()
    expect(screen.getByRole('button', { name: /show reasoning/i }).getAttribute('aria-expanded')).toBe('false')
  })

  it('clears stale recommendation detail while a manual selection awaits validation', () => {
    render(<ReassignmentRationale reasoning={rationale} selectedRiderName="Anna" needsValidation />)
    fireEvent.click(screen.getByRole('button', { name: /show reasoning/i }))
    expect(screen.getByText(/Save edits to let the backend validate/)).toBeTruthy()
    expect(screen.queryByText('Ben ranked first by the backend routing score.')).toBeNull()
  })

  it('explains why an old proposal needs its recommendation refreshed', () => {
    render(<ReassignmentRationale selectedRiderName="Anna" />)
    expect(screen.queryByText(/This proposal was saved before/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /show reasoning/i }))
    expect(screen.getByText(/saved before per-order score details were stored/)).toBeTruthy()
    expect(screen.getByText(/Refresh recommendation/)).toBeTruthy()
  })
})
