import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { API } from './api'
import { displayLabel } from './components/displayLabel'
import SelectMenu from './components/SelectMenu'

type Rider = { id: string; name: string; status: string; current_load_g: number; capacity_g: number; remaining_capacity_g?: number }
type Pickup = { id: string; name: string; address: string }
export type ManagedOrder = {
  id: string; pickup_location_id: string; customer_name?: string | null; raw_address?: string | null
  latitude?: number | null; longitude?: number | null; weight_g: number; priority: string; status: string
  assigned_rider_id: string | null; ocr_status?: string; created_at: string; updated_at: string
}
type AuditEntry = { id: string; action: string; actor_type: string; details: Record<string, unknown>; created_at: string }
type OrderDetails = {
  order: ManagedOrder
  pickup_location: Pickup
  assigned_rider: Rider | null
  assignment_reason: string | null
  routing_distances?: { rider_to_pickup_km?: number | null; pickup_to_delivery_km?: number | null }
  audit_history: AuditEntry[]
}
type Filters = {
  q: string; rider_id: string; rider_status: string; status: string; priority: string
  pickup_location_id: string; assignment_state: string; min_weight_g: string; max_weight_g: string
  created_from: string; created_to: string
}
type Props = {
  riders: Rider[]; pickups: Pickup[]; openDisruptions: { id: string; rider_id: string; status: string }[]
  reloadKey: number; onOrdersChange: (orders: ManagedOrder[]) => void
  onOrderSaved: (order: ManagedOrder) => void
  onRequestReassignment: (order: ManagedOrder, disruptionId: string) => void
}

const PAGE_SIZE = 25
const EMPTY_FILTERS: Filters = {
  q: '', rider_id: '', rider_status: '', status: '', priority: '', pickup_location_id: '',
  assignment_state: '', min_weight_g: '', max_weight_g: '', created_from: '', created_to: '',
}
const SORT_LABELS: Record<string, string> = {
  newest: 'Newest first', oldest: 'Oldest first', priority_high: 'Highest priority',
  priority_low: 'Lowest priority', weight_high: 'Heaviest first', weight_low: 'Lightest first',
  rider: 'Rider name', status: 'Order status',
}

async function readJson<T>(response: Response): Promise<T> {
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data.error?.message || data.detail || `Request failed (${response.status})`)
  return data as T
}

function dateBoundary(day: string, end = false) {
  if (!day) return ''
  const date = new Date(`${day}T${end ? '23:59:59.999' : '00:00:00'}`)
  return Number.isNaN(date.valueOf()) ? '' : date.toISOString()
}

export default function OrderManagement({ riders, pickups, openDisruptions, reloadKey, onOrdersChange, onOrderSaved, onRequestReassignment }: Props) {
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS)
  const [sortBy, setSortBy] = useState('newest')
  const [offset, setOffset] = useState(0)
  const [orders, setOrders] = useState<ManagedOrder[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [listError, setListError] = useState('')
  const [selectedId, setSelectedId] = useState('')
  const [editMode, setEditMode] = useState(false)
  const callback = useRef(onOrdersChange)
  callback.current = onOrdersChange

  const query = useMemo(() => {
    const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset), sort_by: sortBy })
    for (const [key, value] of Object.entries(filters)) {
      if (!value) continue
      if (key === 'created_from' || key === 'created_to') {
        const instant = dateBoundary(value, key === 'created_to')
        if (instant) params.set(key, instant)
      } else params.set(key, value)
    }
    return params.toString()
  }, [filters, offset, sortBy])

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      setLoading(true)
      setListError('')
      fetch(`${API}/orders?${query}`, { credentials: 'include', signal: controller.signal })
        .then(response => readJson<{ items: ManagedOrder[]; total: number }>(response))
        .then(data => {
          setOrders(data.items)
          setTotal(data.total)
          callback.current(data.items)
          if (offset >= data.total && data.total > 0) setOffset(Math.max(0, Math.floor((data.total - 1) / PAGE_SIZE) * PAGE_SIZE))
          if (data.total === 0 && offset !== 0) setOffset(0)
        })
        .catch(error => {
          if (error instanceof DOMException && error.name === 'AbortError') return
          setListError(error instanceof Error ? error.message : 'Could not load orders.')
        })
        .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    }, 180)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [query, reloadKey, offset])

  const activeFilterCount = Object.values(filters).filter(Boolean).length
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1

  function updateFilter<K extends keyof Filters>(key: K, value: Filters[K]) {
    setFilters(current => ({ ...current, [key]: value }))
    setOffset(0)
  }

  function removeFilter(key: keyof Filters) { updateFilter(key, '') }

  function requestReassignment(order: ManagedOrder) {
    const disruption = openDisruptions.find(item => item.status === 'OPEN' && item.rider_id === order.assigned_rider_id)
    if (disruption) onRequestReassignment(order, disruption.id)
  }

  return <section className="panel order-management" aria-labelledby="order-management-title">
    <div className="section-title">
      <div><p className="eyebrow">AUTHORITATIVE STATE</p><h2 id="order-management-title">Order management</h2></div>
      <span>{loading ? 'Updating results…' : `${total.toLocaleString()} matching orders`}</span>
    </div>
    <div className="order-filter-grid">
      <label className="order-search"><span>Search orders</span><input aria-label="Search orders" type="search" maxLength={200} value={filters.q} onChange={event => updateFilter('q', event.target.value)} placeholder="Order ID, customer, address or rider" /></label>
      <label><span>Rider</span><SelectMenu aria-label="Filter by rider" value={filters.rider_id} onChange={event => updateFilter('rider_id', event.target.value)}><option value="">All riders</option>{riders.map(rider => <option key={rider.id} value={rider.id}>{displayLabel(rider.name)}</option>)}</SelectMenu></label>
      <label><span>Rider state</span><SelectMenu aria-label="Filter by rider state" value={filters.rider_status} onChange={event => updateFilter('rider_status', event.target.value)}><option value="">Any state</option><option value="AVAILABLE">Available</option><option value="BUSY">Busy</option><option value="BROKEN">Broken</option><option value="OFFLINE">Offline</option></SelectMenu></label>
      <label><span>Order status</span><SelectMenu aria-label="Filter by order status" value={filters.status} onChange={event => updateFilter('status', event.target.value)}><option value="">All statuses</option><option value="UNPLACED">Unplaced</option><option value="UNASSIGNED">Unassigned</option><option value="ASSIGNED">Assigned</option><option value="IN_TRANSIT">In transit</option><option value="DELIVERED">Delivered</option><option value="FAILED">Failed</option></SelectMenu></label>
      <label><span>Priority</span><SelectMenu aria-label="Filter by priority" value={filters.priority} onChange={event => updateFilter('priority', event.target.value)}><option value="">All priorities</option><option value="HIGH">High</option><option value="NORMAL">Normal</option><option value="LOW">Low</option></SelectMenu></label>
      <label><span>Pickup source</span><SelectMenu aria-label="Filter by pickup source" value={filters.pickup_location_id} onChange={event => updateFilter('pickup_location_id', event.target.value)}><option value="">All sources</option>{pickups.map(pickup => <option key={pickup.id} value={pickup.id}>{displayLabel(pickup.name)}</option>)}</SelectMenu></label>
      <label><span>Assignment</span><SelectMenu aria-label="Filter by assignment" value={filters.assignment_state} onChange={event => updateFilter('assignment_state', event.target.value)}><option value="">All orders</option><option value="ASSIGNED">Has rider</option><option value="UNASSIGNED">No rider</option></SelectMenu></label>
      <label><span>Min weight (g)</span><input aria-label="Minimum weight in grams" type="number" min="1" value={filters.min_weight_g} onChange={event => updateFilter('min_weight_g', event.target.value)} placeholder="Any" /></label>
      <label><span>Max weight (g)</span><input aria-label="Maximum weight in grams" type="number" min="1" value={filters.max_weight_g} onChange={event => updateFilter('max_weight_g', event.target.value)} placeholder="Any" /></label>
      <label><span>Created from</span><input aria-label="Created from date" type="date" value={filters.created_from} onChange={event => updateFilter('created_from', event.target.value)} /></label>
      <label><span>Created to</span><input aria-label="Created to date" type="date" value={filters.created_to} onChange={event => updateFilter('created_to', event.target.value)} /></label>
      <label className="order-sort"><span>Sort results</span><SelectMenu aria-label="Sort orders" value={sortBy} onChange={event => { setSortBy(event.target.value); setOffset(0) }}>{Object.entries(SORT_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</SelectMenu></label>
      <div className="filter-summary"><span className="filter-count">{activeFilterCount} active filter{activeFilterCount === 1 ? '' : 's'}</span><button type="button" className="text-button" disabled={!activeFilterCount} onClick={() => { setFilters(EMPTY_FILTERS); setOffset(0) }}>Clear all</button></div>
    </div>
    {activeFilterCount > 0 && <div className="filter-chips" aria-label="Active filters">{Object.entries(filters).filter(([, value]) => value).map(([key, value]) => <button type="button" className="filter-chip" key={key} onClick={() => removeFilter(key as keyof Filters)} aria-label={`Remove ${key} filter`}><span>{filterLabel(key, value, riders, pickups)}</span><span aria-hidden="true">×</span></button>)}</div>}
    {listError && <div className="inline-error" role="alert">{listError}</div>}
    {loading && <div className="order-loading" role="status"><span className="button-spinner" aria-hidden="true" /> Loading orders…</div>}
    {!loading && !listError && orders.length === 0 && <div className="order-empty"><strong>No matching orders</strong><p>Try a different search or clear filters to see the full queue.</p></div>}
    {orders.length > 0 && <>
      <div className="table-wrap"><table className="managed-orders-table"><thead><tr><th>Order / customer</th><th>Rider / capacity</th><th>Status</th><th>Priority</th><th>Weight</th><th>Pickup source</th><th>Delivery address</th><th>Created / updated</th><th>Actions</th></tr></thead><tbody>{orders.map(order => {
        const rider = riders.find(item => item.id === order.assigned_rider_id)
        const pickup = pickups.find(item => item.id === order.pickup_location_id)
        const disruption = openDisruptions.find(item => item.status === 'OPEN' && item.rider_id === order.assigned_rider_id)
        const canRequestReassignment = disruption && ['ASSIGNED', 'IN_TRANSIT'].includes(order.status)
        return <tr key={order.id}>
          <td><strong title={order.id}>{order.id.slice(-8).toUpperCase()}</strong><small>{displayLabel(order.customer_name || 'Customer not recorded')}</small></td>
          <td>{rider ? <><strong>{displayLabel(rider.name)}</strong><small>{rider.status} · {rider.current_load_g.toLocaleString()} / {rider.capacity_g.toLocaleString()} g</small></> : <span className="muted">No rider assigned</span>}</td>
          <td><span className={`order-status ${order.status.toLowerCase()}`}>{order.status.replace(/_/g, ' ')}</span></td>
          <td><span className={`priority-pill priority-${order.priority.toLowerCase()}`}>{order.priority}</span></td>
          <td>{order.weight_g.toLocaleString()} g</td><td>{displayLabel(pickup?.name || 'Pickup unavailable')}</td>
          <td className="order-address">{displayLabel(order.raw_address || (order.latitude != null && order.longitude != null ? `${order.latitude.toFixed(5)}, ${order.longitude.toFixed(5)}` : 'Location not verified'))}</td>
          <td><time>{new Date(order.created_at).toLocaleString()}</time><small>Updated {new Date(order.updated_at).toLocaleString()}</small></td>
          <td><div className="order-row-actions"><button type="button" className="table-action" onClick={() => { setSelectedId(order.id); setEditMode(false) }}>View</button><button type="button" className="table-action" disabled={!['UNPLACED', 'UNASSIGNED', 'ASSIGNED'].includes(order.status)} title={['UNPLACED', 'UNASSIGNED', 'ASSIGNED'].includes(order.status) ? 'Edit order details' : `Orders in ${order.status} state are read-only`} onClick={() => { setSelectedId(order.id); setEditMode(true) }}>Edit</button>{rider && <button type="button" className="table-action" disabled={!canRequestReassignment} title={canRequestReassignment ? 'Create or open the disruption reassignment proposal' : !disruption ? 'Record an open rider disruption before requesting reassignment' : 'Only assigned or in-transit orders can enter reassignment review'} onClick={() => requestReassignment(order)}>Request reassignment</button>}</div></td>
        </tr>
      })}</tbody></table></div>
      <nav className="order-pagination" aria-label="Order pages"><span>Showing {offset + 1}–{Math.min(offset + orders.length, total)} of {total.toLocaleString()}</span><div><button type="button" className="secondary" disabled={offset === 0 || loading} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>Previous</button><span>Page {currentPage} of {pageCount}</span><button type="button" className="secondary" disabled={currentPage >= pageCount || loading} onClick={() => setOffset(offset + PAGE_SIZE)}>Next</button></div></nav>
    </>}
    <OrderDialog key={selectedId || 'closed'} orderId={selectedId} pickups={pickups} editMode={editMode} onClose={() => setSelectedId('')} onEdit={() => setEditMode(true)} onView={() => setEditMode(false)} onSaved={order => { setOrders(current => current.map(item => item.id === order.id ? order : item)); onOrderSaved(order) }} />
  </section>
}

function filterLabel(key: string, value: string, riders: Rider[], pickups: Pickup[]) {
  const labels: Record<string, string> = { q: 'Search', rider_id: 'Rider', rider_status: 'Rider state', status: 'Status', priority: 'Priority', pickup_location_id: 'Pickup', assignment_state: 'Assignment', min_weight_g: 'Min g', max_weight_g: 'Max g', created_from: 'From', created_to: 'To' }
  const shown = key === 'rider_id' ? riders.find(item => item.id === value)?.name || value : key === 'pickup_location_id' ? pickups.find(item => item.id === value)?.name || value : value
  return `${labels[key] || key}: ${displayLabel(shown)}`
}

function OrderDialog({ orderId, pickups, editMode, onClose, onEdit, onView, onSaved }: {
  orderId: string; pickups: Pickup[]; editMode: boolean; onClose: () => void; onEdit: () => void; onView: () => void; onSaved: (order: ManagedOrder) => void
}) {
  const [details, setDetails] = useState<OrderDetails | null>(null)
  const [form, setForm] = useState({ customer_name: '', raw_address: '', latitude: '', longitude: '', weight_g: '', priority: 'NORMAL', pickup_location_id: '', confirm_location: false })
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)
  const effectId = useRef(orderId)

  useEffect(() => {
    effectId.current = orderId
    if (!orderId) return
    const controller = new AbortController()
    setLoading(true); setError(''); setSaved(false)
    fetch(`${API}/orders/${orderId}/details`, { credentials: 'include', signal: controller.signal })
      .then(readJson<OrderDetails>)
      .then(data => {
        setDetails(data)
        setForm({ customer_name: displayLabel(data.order.customer_name || ''), raw_address: displayLabel(data.order.raw_address || ''), latitude: data.order.latitude == null ? '' : String(data.order.latitude), longitude: data.order.longitude == null ? '' : String(data.order.longitude), weight_g: String(data.order.weight_g), priority: data.order.priority, pickup_location_id: data.order.pickup_location_id, confirm_location: false })
      })
      .catch(reason => { if (!(reason instanceof DOMException && reason.name === 'AbortError')) setError(reason instanceof Error ? reason.message : 'Could not load order details.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [orderId])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!details) return
    if ((form.latitude === '') !== (form.longitude === '')) { setError('Enter both coordinates or leave both blank.'); return }
    const weight = Number(form.weight_g)
    if (!Number.isInteger(weight) || weight <= 0) { setError('Weight must be a positive whole number of grams.'); return }
    const latitude = form.latitude === '' ? null : Number(form.latitude)
    const longitude = form.longitude === '' ? null : Number(form.longitude)
    if (latitude != null && (!Number.isFinite(latitude) || latitude < -90 || latitude > 90)) { setError('Latitude must be between −90 and 90.'); return }
    if (longitude != null && (!Number.isFinite(longitude) || longitude < -180 || longitude > 180)) { setError('Longitude must be between −180 and 180.'); return }
    setSaving(true); setError('')
    try {
      const response = await fetch(`${API}/orders/${orderId}`, {
        method: 'PATCH', credentials: 'include', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...form, weight_g: weight, latitude, longitude, expected_updated_at: details.order.updated_at }),
      })
      const updated = await readJson<ManagedOrder>(response)
      if (effectId.current !== orderId) return
      setDetails(current => current ? { ...current, order: updated } : current)
      setSaved(true); onSaved(updated); onView()
      try {
        const refreshed = await fetch(`${API}/orders/${orderId}/details`, { credentials: 'include' }).then(readJson<OrderDetails>)
        if (effectId.current === orderId) setDetails(refreshed)
      } catch { /* The saved order and refreshed list are authoritative if history refresh is temporarily unavailable. */ }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save order changes.')
    } finally { setSaving(false) }
  }

  if (!orderId) return null
  const order = details?.order
  const canEdit = order ? ['UNPLACED', 'UNASSIGNED', 'ASSIGNED'].includes(order.status) : false
  const addressChanged = order ? (form.raw_address.trim() || null) !== (displayLabel(order.raw_address || '') || null) : false
  const submittedLatitude = form.latitude === '' ? null : Number(form.latitude)
  const submittedLongitude = form.longitude === '' ? null : Number(form.longitude)
  const coordinatesUnchanged = order ? submittedLatitude === order.latitude && submittedLongitude === order.longitude : false
  const needsLocationConfirmation = Boolean(addressChanged && coordinatesUnchanged && order?.latitude != null && order.longitude != null)
  return <div className="dialog-backdrop order-dialog-backdrop" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget && !saving) onClose() }}>
    <section className="dialog-panel order-dialog" role="dialog" aria-modal="true" aria-labelledby="order-dialog-title">
      <div className="section-title"><div><p className="eyebrow">ORDER RECORD</p><h2 id="order-dialog-title">{editMode ? 'Edit order' : 'Order details'}</h2><p className="dialog-intro">{order?.id || orderId}</p></div><button type="button" className="secondary" onClick={onClose} disabled={saving}>Close</button></div>
      {loading && <div className="order-loading"><span className="button-spinner" aria-hidden="true" /> Loading order details…</div>}
      {error && <div className="inline-error" role="alert">{error}</div>}
      {saved && <div className="inline-success" role="status">Order changes saved and recorded in the audit trail.</div>}
      {details && !editMode && <>
        <div className="order-detail-grid">
          <DetailFact label="Status" value={order!.status.replace(/_/g, ' ')} /><DetailFact label="Priority" value={order!.priority} />
          <DetailFact label="Package weight" value={`${order!.weight_g.toLocaleString()} g`} /><DetailFact label="Pickup source" value={displayLabel(details.pickup_location.name)} />
          <DetailFact label="Assigned rider" value={details.assigned_rider ? `${displayLabel(details.assigned_rider.name)} · ${details.assigned_rider.status}` : 'No rider assigned'} />
          <DetailFact label="Rider capacity" value={details.assigned_rider ? `${details.assigned_rider.current_load_g.toLocaleString()} / ${details.assigned_rider.capacity_g.toLocaleString()} g (${(details.assigned_rider.remaining_capacity_g ?? details.assigned_rider.capacity_g - details.assigned_rider.current_load_g).toLocaleString()} g available)` : '—'} />
          <DetailFact label="Created" value={new Date(order!.created_at).toLocaleString()} /><DetailFact label="Last updated" value={new Date(order!.updated_at).toLocaleString()} />
          <DetailFact label="Coordinates" value={order!.latitude != null && order!.longitude != null ? `${order!.latitude.toFixed(5)}, ${order!.longitude.toFixed(5)}` : 'Not verified'} />
          <DetailFact label="Rider → pickup (straight line)" value={details.routing_distances?.rider_to_pickup_km == null ? 'Not available' : `${details.routing_distances.rider_to_pickup_km.toFixed(3)} km`} />
          <DetailFact label="Pickup → delivery (straight line)" value={details.routing_distances?.pickup_to_delivery_km == null ? 'Not available' : `${details.routing_distances.pickup_to_delivery_km.toFixed(3)} km`} />
          <DetailFact label="OCR status" value={order!.ocr_status || 'Not available'} />
        </div>
        <div className="detail-copy"><strong>Customer</strong><p>{displayLabel(order!.customer_name || 'Not recorded')}</p><strong>Delivery address</strong><p>{displayLabel(order!.raw_address || 'Not recorded')}</p><strong>Pickup address</strong><p>{displayLabel(details.pickup_location.address)}</p><strong>Assignment explanation</strong><p>{displayLabel(details.assignment_reason || (details.assigned_rider ? 'Current rider is recorded in the assignment history. The application does not persist a full routing explanation for every legacy assignment.' : 'This order is not currently assigned.'))}</p></div>
        <div className="order-history"><div className="section-title"><div><p className="eyebrow">AUDIT TRAIL</p><h3>Order history</h3></div><span>{details.audit_history.length} events</span></div>{details.audit_history.length === 0 ? <p className="empty">No audit events recorded for this order.</p> : details.audit_history.map(entry => <article className="order-history-item" key={entry.id}><div><strong>{displayLabel(entry.action.replace(/[._]/g, ' '))}</strong><small>{entry.actor_type} · {new Date(entry.created_at).toLocaleString()}</small>{entry.action === 'order.edited' && <ul>{Object.entries((entry.details.changes || {}) as Record<string, { old?: unknown; new?: unknown }>).map(([field, change]) => <li key={field}><span>{field.replace(/_/g, ' ')}</span>: {displayLabel(String(change.old ?? '—'))} → {displayLabel(String(change.new ?? '—'))}</li>)}</ul>}</div></article>)}</div>
        <div className="dialog-actions"><button type="button" className="secondary" disabled={!canEdit} title={canEdit ? 'Edit mutable order details' : 'Orders in this state are read-only'} onClick={onEdit}>Edit order</button></div>
      </>}
      {details && editMode && <>
        {!canEdit && <div className="inline-error">Orders in {order!.status} state are read-only. Use the controlled delivery or failure workflow to change operational state.</div>}
        {order!.status === 'ASSIGNED' && details.assigned_rider && <div className="capacity-note">The order stays with {displayLabel(details.assigned_rider.name)}. A weight increase is checked against the rider’s current bag capacity before it can be saved.</div>}
        <form className="order-edit-form" onSubmit={event => void save(event)}>
          <div className="edit-section"><p className="eyebrow">CUSTOMER & DELIVERY</p>
            <label>Customer name<input maxLength={200} value={form.customer_name} onChange={event => setForm(current => ({ ...current, customer_name: event.target.value }))} /></label>
            <label>Delivery address<textarea rows={3} maxLength={2000} value={form.raw_address} onChange={event => setForm(current => ({ ...current, raw_address: event.target.value }))} /></label>
            <div className="edit-fields"><label>Verified latitude<input type="number" step="any" min="-90" max="90" value={form.latitude} onChange={event => setForm(current => ({ ...current, latitude: event.target.value }))} placeholder="Leave blank if unresolved" /></label><label>Verified longitude<input type="number" step="any" min="-180" max="180" value={form.longitude} onChange={event => setForm(current => ({ ...current, longitude: event.target.value }))} placeholder="Leave blank if unresolved" /></label></div>
            {needsLocationConfirmation && <label className="confirm-location"><input type="checkbox" checked={form.confirm_location} onChange={event => setForm(current => ({ ...current, confirm_location: event.target.checked }))} />I confirm the saved verified coordinates still match this edited address.</label>}
            <p className="field-help">Only enter coordinates confirmed by your address workflow. Blank coordinates keep an order unplaced; this form never guesses a location.</p>
          </div>
          <div className="edit-section"><p className="eyebrow">DISPATCH DETAILS</p>
            <div className="edit-fields"><label>Weight (grams)<input type="number" required min="1" step="1" value={form.weight_g} onChange={event => setForm(current => ({ ...current, weight_g: event.target.value }))} /></label><label>Priority<SelectMenu value={form.priority} onChange={event => setForm(current => ({ ...current, priority: event.target.value }))}><option value="HIGH">High</option><option value="NORMAL">Normal</option><option value="LOW">Low</option></SelectMenu></label></div>
            <label>Pickup source<SelectMenu aria-label="Edit pickup source" value={form.pickup_location_id} onChange={event => setForm(current => ({ ...current, pickup_location_id: event.target.value }))}>{pickups.map(pickup => <option key={pickup.id} value={pickup.id}>{displayLabel(pickup.name)}</option>)}</SelectMenu></label>
            <p className="field-help">Rider assignment and status are controlled by the operations workflows and cannot be changed from this form.</p>
          </div>
          <div className="dialog-actions"><button type="button" className="secondary" disabled={saving} onClick={onView}>Cancel</button><button type="submit" className="primary" disabled={saving || !canEdit}>{saving ? <><span className="button-spinner" aria-hidden="true" /> Saving…</> : 'Save changes'}</button></div>
        </form>
      </>}
    </section>
  </div>
}

function DetailFact({ label, value }: { label: string; value: string }) { return <div className="detail-fact"><span>{label}</span><strong>{value}</strong></div> }
