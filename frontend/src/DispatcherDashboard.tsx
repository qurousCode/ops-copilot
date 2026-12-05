import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import LiveMap from './components/LiveMap'
import { hasValidCoordinates } from './components/coordinates'
import { displayLabel } from './components/displayLabel'
import OperationsNav from './components/OperationsNav'
import ReassignmentRationale, { type ReassignmentReasoning } from './components/ReassignmentRationale'
import SelectMenu from './components/SelectMenu'
import './index.css'
import { API } from './api'
import NewOrderForm from './NewOrderForm'
import OrderManagement, { type ManagedOrder } from './OrderManagement'

type Rider = { id: string; name: string; status: string; current_load_g: number; capacity_g: number; lat: number; lng: number }
type Pickup = { id: string; name: string; address: string; lat: number; lng: number }
type Order = ManagedOrder & { completed_by_rider_id?: string | null; delivered_at?: string | null; ocr_text?: string | null; ocr_confidence?: number | null; structured_address?: Record<string, string> | null; source_image_path?: string | null }
type Change = { order_id: string; from_rider_id: string; to_rider_id: string; reasoning?: ReassignmentReasoning | null }
type Proposal = { id: string; status: string; source_rider_id: string; disruption_id: string; affected_orders: string[]; proposed_changes: Change[]; reasoning: string; warnings: string[]; confidence?: number | null }
type Disruption = { id: string; rider_id: string; type: string; status: string }
type Audit = { id: string; action: string; entity_type: string; entity_id: string; actor_type: string; created_at: string }
type Health = { status?: string; database?: string; ocr?: string; llm?: string; demo_mode?: boolean }
type Dashboard = { riders: Rider[]; pickup_locations: Pickup[]; orders: Order[]; recent_audit: Audit[]; system_health: Health }
type RiderFilter = 'ALL' | 'AVAILABLE' | 'BROKEN'

const emptyDashboard: Dashboard = { riders: [], pickup_locations: [], orders: [], recent_audit: [], system_health: {} }
const liveEvents = ['RIDER_UPDATED', 'ORDER_UPDATED', 'ORDER_ASSIGNED', 'DISRUPTION_CREATED', 'DISRUPTION_UPDATED', 'PROPOSAL_CREATED', 'PROPOSAL_UPDATED', 'PROPOSAL_APPROVED', 'PROPOSAL_REJECTED', 'OCR_UPDATED', 'AUDIT_CREATED', 'SYSTEM_HEALTH_CHANGED', 'REASSIGNMENT_COMMITTED']

async function readJson<T>(url: string): Promise<T> {
  const response = await fetch(url, { credentials: 'include' })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data.error?.message || data.detail || `Request failed (${response.status})`)
  return data as T
}

function DispatcherDashboard({ onLogout }: { onLogout: () => void }) {
  const [dashboard, setDashboard] = useState<Dashboard>(emptyDashboard)
  const [managedOrders, setManagedOrders] = useState<Order[]>([])
  const [orderReloadKey, setOrderReloadKey] = useState(0)
  const [proposals, setProposals] = useState<Proposal[]>([])
  const [editedProposalIds, setEditedProposalIds] = useState<string[]>([])
  const [disruptions, setDisruptions] = useState<Disruption[]>([])
  const [health, setHealth] = useState<Health>({})
  const [selected, setSelected] = useState('')
  const [selectedOrder, setSelectedOrder] = useState('')
  const [showNewOrder, setShowNewOrder] = useState(false)
  const [manualAddress, setManualAddress] = useState('')
  const [manualLat, setManualLat] = useState('')
  const [manualLng, setManualLng] = useState('')
  const [busy, setBusy] = useState(false)
  const [busyAction, setBusyAction] = useState('')
  const [message, setMessage] = useState('')
  const [loading, setLoading] = useState(true)
  const [riderFilter, setRiderFilter] = useState<RiderFilter>('ALL')
  const [sseStatus, setSseStatus] = useState<'CONNECTING' | 'CONNECTED' | 'DISCONNECTED'>('CONNECTING')
  const [hydrated, setHydrated] = useState(false)
  const refreshTimer = useRef<number | undefined>(undefined)
  const pending = useMemo(() => proposals.filter(p => p.status === 'PENDING'), [proposals])

  const refresh = useCallback(async (quiet = false) => {
    try {
      const [d, p, disruptionsResult, h] = await Promise.all([
        readJson<Dashboard>(`${API}/dashboard?include_orders=false`),
        readJson<{ items: Proposal[] }>(`${API}/proposals?limit=200`),
        readJson<Disruption[]>(`${API}/disruptions`),
        readJson<Health>(`${API}/health`),
      ])
      setDashboard(d); setProposals(p.items || []); setEditedProposalIds([]); setDisruptions(disruptionsResult || []); setHealth(h)
      setOrderReloadKey(value => value + 1)
      if (!quiet) setMessage('')
      setHydrated(true)
      return true
    } catch (error) {
      if (!quiet) setMessage(`Could not refresh live data: ${error instanceof Error ? error.message : 'API unavailable'}. Existing data is still shown.`)
      return false
    } finally { setLoading(false) }
  }, [])

  useEffect(() => { void refresh() }, [refresh])

  useEffect(() => {
    if (!hydrated) return
    const events = new EventSource(`${API}/events/stream`, { withCredentials: true })
    setSseStatus('CONNECTING')
    events.onopen = () => setSseStatus('CONNECTED')
    events.onerror = () => setSseStatus('DISCONNECTED')
    const notifyRefresh = () => {
      window.clearTimeout(refreshTimer.current)
      refreshTimer.current = window.setTimeout(() => { void refresh(true) }, 120)
    }
    liveEvents.forEach(type => events.addEventListener(type, notifyRefresh))
    const healthTimer = window.setInterval(() => { void readJson<Health>(`${API}/health`).then(setHealth).catch(() => setHealth(current => ({ ...current, status: 'unavailable' }))) }, 30000)
    return () => { events.close(); window.clearTimeout(refreshTimer.current); window.clearInterval(healthTimer) }
  }, [hydrated, refresh])

  const action = async (url: string, method = 'POST', body?: unknown) => {
    setBusy(true); setBusyAction(url); setMessage('')
    try {
      const response = await fetch(`${API}${url}`, { method, credentials: 'include', headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.error?.message || data.detail || `Request failed (${response.status})`)
      await refresh(true)
      return data
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Request failed'
      setMessage(`${message}. The latest backend state will be refreshed.`)
      await refresh(true)
      setMessage(current => current || `${message}. Existing data is still shown.`)
      return null
    } finally { setBusy(false); setBusyAction('') }
  }

  const resetWorkspace = async () => {
    const result = await action('/demo/reset')
    if (result) setMessage(`Workspace reset complete: ${result.riders} riders, ${result.pickup_locations} pickups, ${result.orders} orders.`)
  }

  const triggerOcrFailure = async () => {
    const result = await action('/demo/failure/ocr')
    if (result) setMessage('One-time OCR failure armed for the next eligible OCR operation.')
  }

  const triggerProposalFailure = async () => {
    const result = await action('/demo/failure/llm')
    if (result) setMessage('One-time proposal failure armed for the next reassignment proposal generation.')
  }

  const selectedProposal = pending.find(p => p.id === selected) || pending[0]
  const riderName = (id: string) => displayLabel(dashboard.riders.find(r => r.id === id)?.name || id.slice(0, 8))
  const orderById = (id: string) => managedOrders.find(o => o.id === id)
  const ocrOrder = managedOrders.find(o => o.id === selectedOrder) || managedOrders.find(o => o.source_image_path) || managedOrders[0]
  const openDisruptions = disruptions.filter(d => d.status === 'OPEN')
  const visibleRiders = dashboard.riders.filter(r => riderFilter === 'ALL' || (riderFilter === 'BROKEN' ? r.status === 'BROKEN' : r.status === riderFilter))

  const requestOrderReassignment = async (order: Order, disruptionId: string) => {
    const result = await action(`/disruptions/${disruptionId}/proposal`, 'POST', {})
    if (result?.proposal?.id) {
      setSelected(result.proposal.id)
      setMessage(`Reassignment proposal opened for order ${order.id.slice(-6)}. Review its rider changes below; no assignment changes until you approve.`)
      document.getElementById('proposal-review')?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    }
  }

  return <>
    <OperationsNav
      area="Dispatcher"
      links={[
        { label: 'Overview', href: '#overview' }, { label: 'Riders', href: '#riders' },
        { label: 'Disruptions', href: '#disruptions' }, { label: 'Proposals', href: '#proposals' },
        { label: 'Orders', href: '#orders' }, { label: 'Address Review', href: '#ocr' },
        { label: 'Activity', href: '#activity' },
      ]}
      connection={{ label: `SSE ${sseStatus.toLowerCase()}`, state: sseStatus }}
      actions={[
        { label: 'New Order', tone: 'accent', onClick: () => setShowNewOrder(true) },
        { label: busyAction === '/demo/reset' ? 'Resetting Workspace…' : 'RESET WORKSPACE', tone: 'quiet', disabled: busy, onClick: () => { void resetWorkspace() } },
        { label: busyAction === '/demo/failure/ocr' ? 'Arming OCR Failure…' : 'TRIGGER OCR FAILURE', tone: 'quiet', disabled: busy || !health.demo_mode, onClick: () => { void triggerOcrFailure() } },
        { label: busyAction === '/demo/failure/llm' ? 'Arming Proposal Failure…' : 'TRIGGER PROPOSAL FAILURE', tone: 'quiet', disabled: busy || !health.demo_mode, onClick: () => { void triggerProposalFailure() } },
        { label: 'Refresh', tone: 'quiet', onClick: () => { void refresh() } },
        { label: 'Log Out', tone: 'danger', onClick: onLogout },
      ]}
    />
    <main className="app-shell" id="page-top">
    <header className="page-heading"><p className="eyebrow">OPS COPILOT / OPERATIONS</p><h1>Dispatch Overview</h1><p className="subheading">Dispatch visibility | backend-authoritative assignments</p></header>

    {showNewOrder && <NewOrderForm pickups={dashboard.pickup_locations} onClose={() => setShowNewOrder(false)} onCreated={result => {
      void refresh(true)
      const shortId = result.order.id.slice(-6).toUpperCase()
      const message = result.assignment.assigned
        ? `Order ${shortId} for ${displayLabel(result.order.customer_name || 'the customer')} was assigned to ${displayLabel(result.assignment.selected_rider_name || 'the selected rider')}. ${displayLabel(result.assignment.explanation)}`
        : result.order.status === 'UNPLACED'
          ? `Order ${shortId} was saved. It stays UNPLACED until its delivery coordinates are verified, so no rider was assigned yet.`
          : `Order ${shortId} was saved as ${result.order.status}. ${displayLabel(result.assignment.explanation)}`
      setMessage(message)
      setShowNewOrder(false)
    }} />}
    <section className="health-strip" aria-label="System health"><HealthItem label="Backend" value={health.status || 'checking'} /><HealthItem label="Database" value={health.database || 'checking'} /><HealthItem label="OCR" value={health.ocr || 'checking'} /><HealthItem label="LLM" value={health.llm || 'checking'} /></section>
    {message && <div className="notice" role="status">{message}</div>}
    {loading && <div className="loading-banner">Loading authoritative dashboard...</div>}

    <section className="panel map-panel" id="overview"><div className="section-title"><div><p className="eyebrow">LIVE OPERATIONS MAP</p><h2>Riders, pickups and deliveries</h2></div><span>{dashboard.riders.length} riders  |  {dashboard.pickup_locations.length} pickups  |  {managedOrders.filter(o => hasValidCoordinates(o.latitude, o.longitude)).length} filtered orders on this page</span></div><LiveMap riders={visibleRiders} orders={managedOrders} pickups={dashboard.pickup_locations} /></section>

    <section className="panel" id="riders"><div className="section-title"><div><p className="eyebrow">LIVE CAPACITY</p><h2>Riders</h2></div><div className="filter-row"><label>Show <SelectMenu aria-label="Filter riders" value={riderFilter} onChange={e => setRiderFilter(e.target.value as RiderFilter)}><option value="ALL">All riders</option><option value="AVAILABLE">Available</option><option value="BROKEN">Broken</option></SelectMenu></label><span>{visibleRiders.length} shown</span></div></div>
      {visibleRiders.length === 0 ? <p className="empty">No riders match this filter.</p> : <div className="rider-grid">{visibleRiders.map(r => <RiderCard key={r.id} rider={r} busy={busy} onBreakdown={async () => { const result = await action(`/riders/${r.id}/simulate-breakdown`, 'POST', {}); if (result) setMessage(`Disruption opened for ${displayLabel(r.name)}. Generate a proposal below.`) }} onRestore={async () => { const result = await action(`/riders/${r.id}/restore`); if (result) { const resolved = result.resolved_disruptions?.length || 0; const invalidated = result.invalidated_proposal_ids?.length || 0; setMessage(`${displayLabel(r.name)} is available again. ${resolved} disruption${resolved === 1 ? '' : 's'} resolved${invalidated ? `; ${invalidated} pending proposal${invalidated === 1 ? '' : 's'} invalidated` : ''}. Existing orders were left unchanged.`) } }} />)}</div>}
    </section>

    <div className="columns">
      <section className="panel" id="disruptions"><div className="section-title"><div><p className="eyebrow">NEEDS REVIEW</p><h2>Disruptions</h2></div><span>{openDisruptions.length} open</span></div>
        {openDisruptions.length === 0 ? <p className="empty">No open disruptions. Record a rider breakdown to open a review.</p> : openDisruptions.map(d => <div className="disruption-row" key={d.id}><div><strong>{riderName(d.rider_id)}</strong><small>{d.type.replace(/_/g, ' ')}</small></div><button disabled={busy} onClick={() => void action(`/disruptions/${d.id}/proposal`, 'POST', {})}>Generate proposal</button></div>)}
      </section>
      <section className="panel" id="proposals"><div className="section-title"><div><p className="eyebrow">HUMAN APPROVAL REQUIRED</p><h2>Pending proposals</h2></div><span>{pending.length} pending</span></div>
        {pending.length === 0 ? <p className="empty">No pending proposals.</p> : <div className="proposal-list">{pending.map(p => <button className={`proposal-item ${selectedProposal?.id === p.id ? 'selected' : ''}`} key={p.id} onClick={() => setSelected(p.id)}><strong>{riderName(p.source_rider_id)}</strong><small>{p.affected_orders.length} affected orders  |  {p.proposed_changes.length} proposed</small></button>)}</div>}
      </section>
    </div>

    {selectedProposal && <section className="panel proposal-detail" id="proposal-review"><div className="section-title"><div><p className="eyebrow">REASSIGNMENT PROPOSAL  -  REVIEW REQUIRED</p><h2>Review reassignment</h2></div><span className="status pending">PENDING</span></div>
      <p className="reasoning">{displayLabel(selectedProposal.reasoning)}</p>
      {selectedProposal.confidence != null && <p className="proposal-confidence">Provider-reported confidence: {Math.round(selectedProposal.confidence * 100)}%  |  recommendation only</p>}
      <div className="proposal-basis"><strong>Recommendation basis</strong><p>The backend checks rider status, remaining capacity, and verifiable rider-to-pickup coordinates. Feasible riders are ranked by a lower-is-better score using Haversine straight-line pickup distance, verified straight-line pickup-to-delivery distance when available, post-assignment capacity utilization, active order count, and priority weighting/bonus.</p></div>
      <p className="approval-note">No order or rider state changes until you choose Approve.</p>
      <p className="reasoning"><strong>Affected orders:</strong> {selectedProposal.affected_orders.map(id => id.slice(-6)).join(', ') || 'None'}  |  <strong>Current rider:</strong> {riderName(selectedProposal.source_rider_id)}</p>
      {selectedProposal.warnings?.length > 0 && <ul className="warnings">{selectedProposal.warnings.map((w, i) => <li key={i}>{displayLabel(w)}</li>)}</ul>}
      <div className="change-list">{selectedProposal.proposed_changes.map((c, i) => { const order = orderById(c.order_id); const edited = editedProposalIds.includes(selectedProposal.id); return <div className="change-row" key={`${c.order_id}-${i}`}><div className="change-order"><strong>{c.order_id.slice(-6)}</strong><small>{riderName(c.from_rider_id)}  to  {order ? `${order.weight_g.toLocaleString()} g  |  ${order.status}` : c.order_id}</small></div><span className="arrow"> to </span><div className="change-target"><SelectMenu aria-label={`Replacement rider for ${c.order_id}`} value={c.to_rider_id} onChange={e => { const changes = selectedProposal.proposed_changes.map(x => x.order_id === c.order_id ? { ...x, to_rider_id: e.target.value, reasoning: null } : x); setEditedProposalIds(ids => ids.includes(selectedProposal.id) ? ids : [...ids, selectedProposal.id]); setProposals(ps => ps.map(p => p.id === selectedProposal.id ? { ...p, proposed_changes: changes } : p)) }}>{dashboard.riders.filter(r => r.id !== selectedProposal.source_rider_id && r.status !== 'BROKEN').map(r => <option key={r.id} value={r.id}>{displayLabel(r.name)} ({r.status}, {(r.capacity_g - r.current_load_g).toLocaleString()} g free)</option>)}</SelectMenu><ReassignmentRationale reasoning={c.reasoning} selectedRiderName={riderName(c.to_rider_id)} needsValidation={edited} /></div></div> })}</div>
      {editedProposalIds.includes(selectedProposal.id) && <p className="proposal-edit-warning" role="status">Rider selections changed. Save edits to revalidate capacity and refresh the explanation before approval.</p>}
      <div className="actions"><button className="secondary" disabled={busy || !selectedProposal.disruption_id} onClick={async () => { if (!selectedProposal.disruption_id) return; const result = await action(`/disruptions/${selectedProposal.disruption_id}/proposal`, 'POST', { force_regenerate: true }); if (result?.proposal?.id) { setSelected(result.proposal.id); setMessage('Recommendation refreshed with per-order explanations. Existing assignments are unchanged until approval.') } }}>Refresh recommendation</button><button className="secondary" disabled={busy} onClick={() => void action(`/proposals/${selectedProposal.id}/reject`, 'POST', { dispatcher_note: 'Rejected by dispatcher.' })}>Reject</button><button className="secondary" disabled={busy} onClick={async () => { const changes = selectedProposal.proposed_changes.map(({ order_id, from_rider_id, to_rider_id }) => ({ order_id, from_rider_id, to_rider_id })); const result = await action(`/proposals/${selectedProposal.id}`, 'PATCH', { proposed_changes: changes, dispatcher_note: 'Edited in dispatcher console.' }); if (result) { setProposals(ps => ps.map(p => p.id === selectedProposal.id ? result as Proposal : p)); setEditedProposalIds(ids => ids.filter(id => id !== selectedProposal.id)); setMessage('Selections validated by the backend; the per-order explanations have been recalculated.') } }}>Save edits</button><button className="primary" disabled={busy || editedProposalIds.includes(selectedProposal.id) || selectedProposal.proposed_changes.length === 0} onClick={() => void action(`/proposals/${selectedProposal.id}/approve`, 'POST', { dispatcher_note: 'Approved in dispatcher console.' })}>Approve and reassign</button></div>
    </section>}

    <div id="orders"><OrderManagement riders={dashboard.riders} pickups={dashboard.pickup_locations} openDisruptions={openDisruptions} reloadKey={orderReloadKey} onOrdersChange={orders => setManagedOrders(orders as Order[])} onOrderSaved={() => { setMessage('Order updated and audited. The order list and operational map are refreshing.'); void refresh(true) }} onRequestReassignment={(order, disruptionId) => { void requestOrderReassignment(order as Order, disruptionId) }} /></div>

    <section className="panel ocr-panel" id="ocr"><div className="section-title"><div><p className="eyebrow">ADDRESS IMAGE  to  OCR  to  REVIEW</p><h2>OCR workbench</h2></div><span>Unresolved addresses stay UNPLACED until corrected</span></div>
        {managedOrders.length === 0 ? <p className="empty">No orders are on this filtered page. Clear the order filters or create an order through the dashboard.</p> : <>
        <div className="ocr-select"><label>Order <SelectMenu aria-label="OCR order" value={ocrOrder?.id || ''} onChange={e => setSelectedOrder(e.target.value)}>{managedOrders.map(o => <option key={o.id} value={o.id}>{o.id.slice(-6)}  |  {o.status}  |  {o.ocr_status || 'NOT_PROCESSED'}</option>)}</SelectMenu></label><label className="upload-control">Upload address image<input type="file" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp" disabled={busy || !ocrOrder} onChange={async e => { const input = e.currentTarget; const file = input.files?.[0]; if (!file || !ocrOrder) return; setBusy(true); setMessage(''); try { const form = new FormData(); form.append('file', file); const response = await fetch(`${API}/orders/${ocrOrder.id}/address-image`, { method: 'POST', credentials: 'include', body: form }); const data = await response.json().catch(() => ({})); if (!response.ok) throw new Error(data.error?.message || data.detail || `Upload failed (${response.status})`); await refresh(true); setMessage(data.order?.ocr_status === 'FAILED' ? `OCR failed for order ${ocrOrder.id.slice(-6)}. Review the error status, retry, or enter a confirmed address.` : data.order?.status === 'UNPLACED' ? `Order ${ocrOrder.id.slice(-6)} remains UNPLACED. Review OCR text and enter a confirmed location.` : `Address image processed for order ${ocrOrder.id.slice(-6)}.`) } catch (error) { setMessage(error instanceof Error ? error.message : 'Image upload failed'); await refresh(true) } finally { setBusy(false); input.value = '' } }} /></label></div>
        {ocrOrder && <div className="ocr-detail"><div className="ocr-image">{ocrOrder.source_image_path ? <img src={`${API}/orders/${ocrOrder.id}/address-image`} alt={`Uploaded address label for ${ocrOrder.id}`} /> : <span>No image uploaded</span>}</div><div className="ocr-results"><div className="ocr-facts"><span>OCR <strong>{ocrOrder.ocr_status || 'NOT_PROCESSED'}</strong></span><span>Order state <strong className={ocrOrder.status === 'UNPLACED' ? 'needs-review' : ''}>{ocrOrder.status}</strong></span><span>Confidence <strong>{ocrOrder.ocr_confidence == null ? ' - ' : `${Math.round(ocrOrder.ocr_confidence * 100)}%`}</strong></span><span>Location <strong>{hasValidCoordinates(ocrOrder.latitude, ocrOrder.longitude) ? `${ocrOrder.latitude!.toFixed(5)}, ${ocrOrder.longitude!.toFixed(5)}` : 'Unresolved'}</strong></span></div><label>Raw OCR / address text<textarea rows={3} value={manualAddress || displayLabel(ocrOrder.ocr_text || ocrOrder.raw_address || '')} onChange={e => setManualAddress(e.target.value)} placeholder="Upload an image or enter the delivery address" /></label><p className="structured-address">Structured address: {ocrOrder.structured_address && displayLabel(Object.values(ocrOrder.structured_address).filter(Boolean).join(', ')) || 'Not available yet'}</p>{ocrOrder.status === 'UNPLACED' && <p className="unplaced-help">{ocrOrder.ocr_status === 'LOW_CONFIDENCE' ? 'OCR confidence was below the configured threshold.' : ocrOrder.ocr_status === 'FAILED' ? 'OCR or address resolution failed.' : 'No trusted coordinates were resolved.'} Enter a confirmed location below; coordinates are never guessed.</p>}<div className="manual-fields"><input aria-label="Confirmed latitude" type="number" step="any" placeholder="Confirmed latitude" value={manualLat} onChange={e => setManualLat(e.target.value)} /><input aria-label="Confirmed longitude" type="number" step="any" placeholder="Confirmed longitude" value={manualLng} onChange={e => setManualLng(e.target.value)} /><button className="secondary" disabled={busy || !ocrOrder.source_image_path} onClick={() => void action(`/orders/${ocrOrder.id}/ocr/retry`)}>Retry OCR</button><button className="primary" disabled={busy || !manualAddress.trim() || !manualLat || !manualLng} onClick={async () => { const result = await action(`/orders/${ocrOrder.id}/manual-address`, 'POST', { raw_address: manualAddress, latitude: Number(manualLat), longitude: Number(manualLng) }); if (result) { setManualLat(''); setManualLng(''); setManualAddress(''); setMessage('Confirmed address saved. The order location is now resolved.') } }}>Save confirmed address</button></div></div></div>}
      </>}
    </section>

    <section className="panel audit-panel" id="activity"><div className="section-title"><div><p className="eyebrow">RECENT ACTIVITY</p><h2>Audit timeline</h2></div><span>{dashboard.recent_audit.length} events</span></div>{dashboard.recent_audit.length === 0 ? <p className="empty">No audit activity yet.</p> : <div className="audit-list">{dashboard.recent_audit.slice(0, 12).map(item => <div className="audit-item" key={item.id}><span className="audit-dot" /><div><strong>{formatAuditAction(item.action)}</strong><small>{displayLabel(item.entity_type)}  |  {item.entity_id.slice(-6)}  |  {displayLabel(item.actor_type)}</small></div><time>{new Date(item.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</time></div>)}</div>}</section>
    </main>
  </>
}

function HealthItem({ label, value }: { label: string; value: string }) { const state = value === 'ok' || value === 'on' || value.startsWith('ready') ? 'good' : value === 'unavailable' || value.startsWith('degraded') || value === 'error' ? 'bad' : ''; return <div className="health-item"><span>{label}</span><strong data-state={state}>{value}</strong></div> }

function formatAuditAction(action: string) {
  if (/^demo\./i.test(action)) return 'Workspace update'
  return displayLabel(action.replace(/[._]/g, ' '))
}

function RiderCard({ rider, busy, onBreakdown, onRestore }: { rider: Rider; busy: boolean; onBreakdown: () => void; onRestore: () => void }) {
  const pct = rider.capacity_g > 0 ? Math.max(0, Math.min(100, rider.current_load_g / rider.capacity_g * 100)) : 0
  return <article className={`rider-card ${rider.status === 'BROKEN' ? 'broken' : ''}`}><div className="rider-heading"><strong>{displayLabel(rider.name)}</strong><span className={`status ${rider.status.toLowerCase()}`}>{rider.status}</span></div><div className="load-track"><i style={{ width: `${pct}%` }} /></div><small>{rider.current_load_g.toLocaleString()} / {rider.capacity_g.toLocaleString()} g  |  {(rider.capacity_g - rider.current_load_g).toLocaleString()} g free</small>{rider.status === 'BROKEN' ? <button className="text-button restore-button" disabled={busy} onClick={onRestore}>Restore rider</button> : <button className="text-button" disabled={busy} onClick={onBreakdown}>Record breakdown</button>}</article>
}



export default DispatcherDashboard
