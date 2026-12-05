import { useCallback, useEffect, useState } from 'react'
import LiveMap from '../components/LiveMap'
import { hasValidCoordinates } from '../components/coordinates'
import { displayLabel } from '../components/displayLabel'
import OperationsNav from '../components/OperationsNav'
import { API } from '../api'
import type { Identity } from '../App'

type Rider = { id: string; name: string; status: string; current_load_g: number; capacity_g: number; remaining_capacity_g: number; lat: number; lng: number }
type Pickup = { id: string; name: string; address: string; lat: number; lng: number; created_at: string }
type Order = { id: string; pickup_location: Pickup; customer_name?: string | null; raw_address: string | null; structured_address: Record<string, string> | null; latitude: number | null; longitude: number | null; weight_g: number; priority: string; status: string; created_at: string; updated_at: string; delivered_at: string | null }
type RiderData = { rider: Rider; active_orders: Order[]; order_history: Order[]; pickup_locations: Pickup[] }
type OrderAction = Order & { rider: Rider }

async function getData<T>(response: Response): Promise<T> {
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data.error?.message || data.detail || `Request failed (${response.status})`)
  return data as T
}

export default function RiderDashboard({ identity, onLogout }: { identity: Identity; onLogout: () => void }) {
  const [data, setData] = useState<RiderData | null>(null)
  const [loading, setLoading] = useState(true)
  const [busyOrder, setBusyOrder] = useState('')
  const [message, setMessage] = useState('')
  const [deliveryToConfirm, setDeliveryToConfirm] = useState<Order | null>(null)
  const [sse, setSse] = useState<'CONNECTING' | 'CONNECTED' | 'DISCONNECTED'>('CONNECTING')
  const riderId = data?.rider.id

  const refresh = useCallback(async (quiet = false) => {
    try {
      const response = await fetch(`${API}/rider/me/dashboard`, { credentials: 'include' })
      setData(await getData<RiderData>(response))
      if (!quiet) setMessage('')
    } catch (error) {
      if (!quiet) setMessage(error instanceof Error ? error.message : 'Could not load your delivery information.')
    } finally { setLoading(false) }
  }, [])

  useEffect(() => { void refresh() }, [refresh])

  useEffect(() => {
    if (!riderId) return
    const stream = new EventSource(`${API}/events/stream`, { withCredentials: true })
    setSse('CONNECTING')
    stream.onopen = () => setSse('CONNECTED')
    stream.onerror = () => setSse('DISCONNECTED')
    let timer = 0
    const update = () => { window.clearTimeout(timer); timer = window.setTimeout(() => { void refresh(true) }, 120) }
    for (const event of ['RIDER_UPDATED', 'ORDER_UPDATED', 'ORDER_ASSIGNED', 'SYSTEM_HEALTH_CHANGED']) stream.addEventListener(event, update)
    return () => { stream.close(); window.clearTimeout(timer) }
  }, [riderId, refresh])

  async function setOrderStatus(order: Order, status: 'IN_TRANSIT' | 'DELIVERED') {
    setBusyOrder(order.id)
    setMessage('')
    try {
      const response = await fetch(`${API}/rider/me/orders/${order.id}/status`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status }),
      })
      const action = await getData<OrderAction>(response)
      const { rider: updatedRider, ...updatedOrder } = action
      setData(current => current ? {
        ...current,
        rider: updatedRider,
        active_orders: status === 'DELIVERED'
          ? current.active_orders.filter(item => item.id !== order.id)
          : current.active_orders.map(item => item.id === order.id ? updatedOrder : item),
        order_history: status === 'DELIVERED'
          ? [updatedOrder, ...current.order_history.filter(item => item.id !== order.id)].slice(0, 50)
          : current.order_history,
      } : current)
      if (status === 'DELIVERED') setDeliveryToConfirm(null)
      setMessage(status === 'DELIVERED' ? `Order ${order.id.slice(-6).toUpperCase()} marked delivered and moved to your history.` : 'Delivery started.')
      void refresh(true)
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Could not update this delivery.')
    } finally { setBusyOrder('') }
  }

  if (loading && !data) return <main className="auth-loading"><span className="login-spinner" aria-hidden="true" /><p>Loading your rider dashboard…</p></main>
  if (!data) return <main className="app-shell"><div className="notice" role="alert">{message || 'Your rider information is unavailable.'}</div><button className="secondary" onClick={() => void refresh()}>Try again</button><button className="secondary rider-logout" onClick={onLogout}>Log out</button></main>

  const { rider } = data
  const usage = rider.capacity_g ? Math.min(100, Math.max(0, (rider.current_load_g / rider.capacity_g) * 100)) : 0
  const mapRider = { id: rider.id, name: rider.name, status: rider.status, current_load_g: rider.current_load_g, capacity_g: rider.capacity_g, lat: rider.lat, lng: rider.lng }

  return <>
    <OperationsNav
      area="Rider"
      links={[{ label: 'Overview', href: '#rider-overview' }, { label: 'My Deliveries', href: '#rider-deliveries' }, { label: 'History', href: '#rider-history' }]}
      connection={{ label: `SSE ${sse.toLowerCase()}`, state: sse }}
      actions={[{ label: 'Refresh', tone: 'quiet', onClick: () => { void refresh() } }, { label: 'Log Out', tone: 'danger', onClick: onLogout }]}
    />
    <main className="app-shell rider-shell" id="page-top">
    <header className="page-heading"><p className="eyebrow">OPS COPILOT / RIDER PORTAL</p><h1>My Deliveries</h1><p className="subheading">Your assignments and delivery progress, updated from dispatch.</p></header>

    {message && <div className="notice" role="status">{message}</div>}
    <section className="rider-summary panel" id="rider-overview">
      <div className="rider-summary-top"><div><p className="eyebrow">SIGNED IN RIDER</p><h2>{displayLabel(rider.name)}</h2><p className="rider-username">Account: {identity.username}</p></div><span className={`status ${rider.status.toLowerCase()}`}>{rider.status}</span></div>
      <div className="rider-capacity"><div className="rider-capacity-label"><span>Bag capacity</span><strong>{rider.current_load_g.toLocaleString()} / {rider.capacity_g.toLocaleString()} g</strong></div><div className="load-track"><i style={{ width: `${usage}%` }} /></div><small>{rider.remaining_capacity_g.toLocaleString()} g remaining</small></div>
      <div className="rider-location"><span>Last reported location</span><strong>{hasValidCoordinates(rider.lat, rider.lng) ? `${rider.lat.toFixed(5)}, ${rider.lng.toFixed(5)}` : 'No verified location available'}</strong></div>
    </section>

    <section className="panel map-panel"><div className="section-title"><div><p className="eyebrow">MY OPERATIONS MAP</p><h2>Your rider and deliveries</h2></div><span>{data.active_orders.length} active · {data.pickup_locations.length} pickup locations</span></div><LiveMap riders={[mapRider]} orders={data.active_orders.map(order => ({ id: order.id, assigned_rider_id: rider.id, status: order.status, priority: order.priority, weight_g: order.weight_g, latitude: order.latitude, longitude: order.longitude }))} pickups={data.pickup_locations} /></section>

    <section className="panel" id="rider-deliveries"><div className="section-title"><div><p className="eyebrow">CURRENT ASSIGNMENTS</p><h2>Active deliveries</h2></div><span>{data.active_orders.length} active</span></div>
      {data.active_orders.length === 0 ? <div className="rider-empty"><strong>You’re all caught up.</strong><p>There are no active orders assigned to you right now. New assignments will appear here automatically.</p></div> : <div className="rider-order-list">{data.active_orders.map(order => <article className="rider-order-card" key={order.id}>
        <div className="rider-order-heading"><div><p className="eyebrow">ORDER {order.id.slice(-6).toUpperCase()}</p><h3>{displayLabel(order.raw_address || 'Delivery address pending')}</h3></div><span className={`order-status ${order.status.toLowerCase()}`}>{order.status.replace('_', ' ')}</span></div>
        <div className="rider-order-facts"><span><small>Priority</small><strong>{order.priority}</strong></span><span><small>Package weight</small><strong>{order.weight_g.toLocaleString()} g</strong></span><span><small>Pickup</small><strong>{displayLabel(order.pickup_location.name)}</strong></span><span><small>Destination</small><strong>{hasValidCoordinates(order.latitude, order.longitude) ? `${order.latitude.toFixed(4)}, ${order.longitude!.toFixed(4)}` : 'Location pending'}</strong></span></div>
        <p className="rider-pickup-address">{displayLabel(order.pickup_location.address)}</p>
        {order.status === 'ASSIGNED' && <button className="primary rider-order-action" disabled={Boolean(busyOrder)} onClick={() => void setOrderStatus(order, 'IN_TRANSIT')}>{busyOrder === order.id ? 'Updating…' : 'Start delivery'}</button>}
        {order.status === 'IN_TRANSIT' && <button className="primary rider-order-action" disabled={Boolean(busyOrder)} onClick={() => setDeliveryToConfirm(order)}>{busyOrder === order.id ? 'Updating…' : 'Mark as Delivered'}</button>}
      </article>)}</div>}
    </section>

    <section className="panel" id="rider-history"><div className="section-title"><div><p className="eyebrow">DELIVERY RECORD</p><h2>Recent order history</h2></div><span>{data.order_history.length} recorded</span></div>
      {data.order_history.length === 0 ? <p className="empty">Completed deliveries will appear here.</p> : <div className="table-wrap"><table><thead><tr><th>Order</th><th>Status</th><th>Priority</th><th>Weight</th><th>Destination</th><th>Delivered at</th></tr></thead><tbody>{data.order_history.map(order => <tr key={order.id}><td>{order.id.slice(-6).toUpperCase()}</td><td><span className={`order-status ${order.status.toLowerCase()}`}>{order.status}</span></td><td>{order.priority}</td><td>{order.weight_g.toLocaleString()} g</td><td>{displayLabel(order.raw_address || 'Address unavailable')}</td><td>{new Date(order.updated_at).toLocaleString()}</td></tr>)}</tbody></table></div>}
    </section>
    {deliveryToConfirm && <div className="dialog-backdrop">
      <section className="dialog-panel delivery-confirm-dialog" role="alertdialog" aria-modal="true" aria-labelledby="delivery-confirm-title" aria-describedby="delivery-confirm-description">
        <p className="eyebrow">DELIVERY COMPLETION</p>
        <h2 id="delivery-confirm-title">Mark order #{deliveryToConfirm.id.slice(-6).toUpperCase()} as delivered?</h2>
        <p id="delivery-confirm-description">This removes the order from your active deliveries, updates your bag load, and keeps the delivery in your history.</p>
        <div className="dialog-actions"><button className="secondary" disabled={Boolean(busyOrder)} onClick={() => setDeliveryToConfirm(null)}>Cancel</button><button className="primary" disabled={Boolean(busyOrder)} onClick={() => void setOrderStatus(deliveryToConfirm, 'DELIVERED')}>{busyOrder === deliveryToConfirm.id ? 'Saving delivery...' : 'Mark Delivered'}</button></div>
      </section>
    </div>}  </main>
  </>
}
