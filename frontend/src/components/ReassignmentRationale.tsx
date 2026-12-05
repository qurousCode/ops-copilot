import { useId, useState } from 'react'
import { displayLabel } from './displayLabel'

export type ReassignmentReasoning = {
  summary: string
  decision_source: 'system_recommendation' | 'dispatcher_selected'
  selected_rider_id: string
  selected_rider_name: string
  rider_status: string
  order_weight_g: number
  current_load_g: number
  capacity_g: number
  remaining_capacity_g: number
  capacity_utilization_after: number
  pickup_distance_km: number
  delivery_distance_km: number | null
  active_order_count: number
  priority: string
  priority_distance_factor: number
  priority_capacity_factor: number
  priority_workload_factor: number
  priority_bonus: number
  routing_score: number
  score_direction: 'lower_is_better'
  score_components: {
    pickup_distance: number
    delivery_distance: number | null
    capacity_utilization: number
    active_workload: number
    priority_adjustment: number
  }
  score_coefficients?: {
    pickup_distance: number
    delivery_distance: number
    capacity_utilization: number
    active_workload: number
  } | null
  rank: number
  feasible_candidate_count: number
  selection_basis: string
  other_feasible_candidates: Array<{
    rider_id: string
    rider_name: string
    rider_status: string
    routing_score: number
    rank: number
    remaining_capacity_g: number
  }>
  excluded_candidates: Array<{
    rider_id: string
    rider_name: string
    rider_status: string
    reason: string
  }>
}

type Props = {
  reasoning?: ReassignmentReasoning | null
  selectedRiderName: string
  needsValidation?: boolean
}

const score = (value: number) => value.toFixed(6)
const factor = (value: number) => Number.isInteger(value) ? value.toFixed(1) : value.toFixed(6)

export default function ReassignmentRationale({ reasoning, selectedRiderName, needsValidation = false }: Props) {
  const [expanded, setExpanded] = useState(false)
  const panelId = useId()
  const isManual = reasoning?.decision_source === 'dispatcher_selected'
  const components = reasoning ? [
    ['Pickup distance', reasoning.score_components.pickup_distance],
    ['Delivery distance', reasoning.score_components.delivery_distance],
    ['Post assignment capacity', reasoning.score_components.capacity_utilization],
    ['Active workload', reasoning.score_components.active_workload],
    ['Priority adjustment', reasoning.score_components.priority_adjustment],
  ] as const : []
  const coefficients = reasoning?.score_coefficients

  return <section className={`reassignment-rationale${!reasoning || needsValidation ? ' rationale-pending' : ''}`}>
    <button
      className="rationale-toggle"
      type="button"
      aria-expanded={expanded}
      aria-controls={panelId}
      onClick={() => setExpanded(open => !open)}
    >
      <span>{expanded ? 'HIDE REASONING' : 'SHOW REASONING'}</span>
      <span aria-hidden="true" className="rationale-toggle-icon">{expanded ? '−' : '+'}</span>
    </button>
    <div className="rationale-content" id={panelId} hidden={!expanded}>
      {expanded && (needsValidation || !reasoning ? <>
        <strong>WHY {displayLabel(selectedRiderName).toUpperCase()}?</strong>
        <p>{needsValidation
          ? `You selected ${displayLabel(selectedRiderName)}. Save edits to let the backend validate this rider and calculate a fresh score breakdown.`
          : 'This proposal was saved before per-order score details were stored. Click “Refresh recommendation” below to recalculate the explanation. This does not change any rider or order assignment.'}</p>
      </> : <>
        <div className="rationale-heading">
          <strong>WHY {displayLabel(reasoning.selected_rider_name).toUpperCase()}?</strong>
          <span>{isManual ? 'DISPATCHER-SELECTED' : 'SYSTEM RECOMMENDATION'}</span>
        </div>
        <p>{displayLabel(reasoning.summary)}</p>
        <div className="rationale-facts">
          <span>Operational: <b>{reasoning.rider_status}</b></span>
          <span>Load before: <b>{reasoning.current_load_g.toLocaleString()} g</b></span>
          <span>Order weight: <b>{reasoning.order_weight_g.toLocaleString()} g</b></span>
          <span>Capacity: <b>{reasoning.capacity_g.toLocaleString()} g</b></span>
          <span>Bag after assignment: <b>{(reasoning.capacity_utilization_after * 100).toFixed(2)}%</b></span>
          <span>Rider to pickup: <b>{reasoning.pickup_distance_km.toFixed(6)} km straight-line</b></span>
          {reasoning.delivery_distance_km !== null
            ? <span>Pickup to delivery: <b>{reasoning.delivery_distance_km.toFixed(6)} km straight-line</b></span>
            : <span>Delivery leg: <b>omitted; destination coordinates are unverified</b></span>}
          <span>Active orders at evaluation: <b>{reasoning.active_order_count}</b></span>
        </div>

        <div className="rationale-score">
          <span>Routing score <b>{score(reasoning.routing_score)}</b> <small>abstract score units; lower is better</small></span>
          <span>Rank <b>{reasoning.rank} of {reasoning.feasible_candidate_count}</b> feasible candidates</span>
        </div>

        <div className="rationale-math">
          <h4>Score calculation</h4>
          {coefficients ? <>
            <p className="rationale-formula">Score = pickup km × pickup coefficient × priority distance factor + verified delivery km × delivery coefficient + post-assignment load ÷ capacity × capacity coefficient × priority capacity factor + active orders × workload coefficient × priority workload factor − priority bonus</p>
            <ul className="rationale-calculations">
              <li><span>Pickup</span><code>{reasoning.pickup_distance_km.toFixed(6)} km × {factor(coefficients.pickup_distance)} × {factor(reasoning.priority_distance_factor)} = {score(reasoning.score_components.pickup_distance)}</code></li>
              {reasoning.delivery_distance_km !== null && reasoning.score_components.delivery_distance !== null
                ? <li><span>Delivery</span><code>{reasoning.delivery_distance_km.toFixed(6)} km × {factor(coefficients.delivery_distance)} = {score(reasoning.score_components.delivery_distance)}</code></li>
                : <li><span>Delivery</span><code>Omitted because destination coordinates are unverified</code></li>}
              <li><span>Capacity</span><code>({reasoning.current_load_g} + {reasoning.order_weight_g}) ÷ {reasoning.capacity_g} × {factor(coefficients.capacity_utilization)} × {factor(reasoning.priority_capacity_factor)} = {score(reasoning.score_components.capacity_utilization)}</code></li>
              <li><span>Workload</span><code>{reasoning.active_order_count} × {factor(coefficients.active_workload)} × {factor(reasoning.priority_workload_factor)} = {score(reasoning.score_components.active_workload)}</code></li>
              <li><span>Priority</span><code>− {score(reasoning.priority_bonus)} = {score(reasoning.score_components.priority_adjustment)}</code></li>
            </ul>
            <p className="rationale-total">{[
              score(reasoning.score_components.pickup_distance),
              reasoning.score_components.delivery_distance === null ? null : score(reasoning.score_components.delivery_distance),
              score(reasoning.score_components.capacity_utilization),
              score(reasoning.score_components.active_workload),
            ].filter(value => value !== null).join(' + ')} − {score(reasoning.priority_bonus)} = <b>{score(reasoning.routing_score)}</b></p>
          </> : <p className="rationale-pending-copy">This saved explanation predates the stored score coefficients. Refresh the recommendation to show the full reproducible calculation.</p>}
          <p className="rationale-priority">Priority: {reasoning.priority}. Coefficients are the configured routing weights; the distances are Haversine straight-line distances, not road travel estimates.</p>
        </div>

        <details className="rationale-details">
          <summary>View candidate comparison and exclusions</summary>
          <p className="rationale-basis">{displayLabel(reasoning.selection_basis)}</p>
          <h4>Weighted score contributions</h4>
          <ul>{components.map(([label, value]) => <li key={label}>
            <span>{label}</span><b>{value === null ? 'Omitted: no verified delivery leg' : score(value)}</b>
          </li>)}</ul>
          <h4>Other feasible riders</h4>
          {reasoning.other_feasible_candidates.length === 0
            ? <p>No other feasible riders at this evaluation.</p>
            : <ul>{reasoning.other_feasible_candidates.map(candidate => <li key={candidate.rider_id}>
              <span>{displayLabel(candidate.rider_name)} ({candidate.rider_status}) | rank {candidate.rank} | {candidate.remaining_capacity_g.toLocaleString()} g free</span>
              <b>{score(candidate.routing_score)}</b>
            </li>)}</ul>}
          <h4>Why other riders were excluded</h4>
          {reasoning.excluded_candidates.length === 0
            ? <p>No excluded riders were returned by the backend scorer.</p>
            : <ul>{reasoning.excluded_candidates.map(candidate => <li key={candidate.rider_id}>
              <span>{displayLabel(candidate.rider_name)} ({candidate.rider_status})</span><b>{displayLabel(candidate.reason)}</b>
            </li>)}</ul>}
        </details>
      </>)}
    </div>
  </section>
}
