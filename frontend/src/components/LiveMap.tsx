import { useEffect, useMemo } from 'react'
import { divIcon, latLngBounds, type LatLngExpression } from 'leaflet'
import { MapContainer, Marker, Popup, TileLayer, useMap } from 'react-leaflet'
import 'leaflet/dist/leaflet.css'
import { hasValidCoordinates } from './coordinates'
import { displayLabel } from './displayLabel'

type Rider = { id: string; name: string; status: string; current_load_g: number; capacity_g: number; lat: number; lng: number }
type Pickup = { id: string; name: string; address: string; lat: number; lng: number }
type Order = { id: string; assigned_rider_id: string | null; status: string; priority: string; weight_g: number; latitude?: number | null; longitude?: number | null }

function markerIcon(kind: string, glyph: string) {
  return divIcon({
    className: `ops-marker-wrap ops-marker-wrap-${kind}`,
    html: `<span class="ops-marker ops-marker-${kind}"><span>${glyph}</span></span>`,
    iconSize: [34, 40],
    iconAnchor: [17, 35],
    popupAnchor: [0, -34],
  })
}

const riderIcon = markerIcon('rider', 'R')
const brokenIcon = markerIcon('broken', '!')
const pickupIcon = markerIcon('pickup', 'P')
const deliveryIcon = markerIcon('delivery', 'D')
const unassignedIcon = markerIcon('unassigned', 'D')
const failedIcon = markerIcon('failed', '×')

function FitBounds({ points }: { points: LatLngExpression[] }) {
  const map = useMap()
  useEffect(() => {
    if (points.length === 0) return
    if (points.length === 1) map.setView(points[0], 12, { animate: false })
    else map.fitBounds(latLngBounds(points), { padding: [36, 36], maxZoom: 13, animate: false })
  }, [map, points])
  return null
}

export default function LiveMap({ riders, orders, pickups }: { riders: Rider[]; orders: Order[]; pickups: Pickup[] }) {
  const placedOrders = orders.filter(order => order.status !== 'DELIVERED' && hasValidCoordinates(order.latitude, order.longitude))
  const placedRiders = riders.filter(rider => hasValidCoordinates(rider.lat, rider.lng))
  const placedPickups = pickups.filter(pickup => hasValidCoordinates(pickup.lat, pickup.lng))
  const points = useMemo<LatLngExpression[]>(() => [
    ...riders.filter(r => hasValidCoordinates(r.lat, r.lng)).map(r => [r.lat, r.lng] as LatLngExpression),
    ...orders.filter(o => o.status !== 'DELIVERED' && hasValidCoordinates(o.latitude, o.longitude)).map(o => [o.latitude as number, o.longitude as number] as LatLngExpression),
    ...pickups.filter(p => hasValidCoordinates(p.lat, p.lng)).map(p => [p.lat, p.lng] as LatLngExpression),
  ], [riders, orders, pickups])
  const center: LatLngExpression | undefined = points[0]

  if (!center) return <div className="map-frame" aria-label="Live operations map"><div className="map-empty">No verified coordinates are available. Unplaced orders remain in the queue.</div></div>

  return <div className="map-frame" aria-label="Live operations map">
    <MapContainer center={center} zoom={11} scrollWheelZoom className="ops-map">
      <TileLayer attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
      <FitBounds points={points} />
      {placedPickups.map(p => <Marker key={`pickup-${p.id}`} position={[p.lat, p.lng]} icon={pickupIcon}><Popup><div className="map-popup"><strong>Pickup · {displayLabel(p.name)}</strong><span>{displayLabel(p.address)}</span><small>{p.lat.toFixed(5)}, {p.lng.toFixed(5)}</small></div></Popup></Marker>)}
      {placedRiders.map(r => <Marker key={`rider-${r.id}`} position={[r.lat, r.lng]} icon={r.status === 'BROKEN' ? brokenIcon : riderIcon}><Popup><div className="map-popup"><strong>{displayLabel(r.name)}</strong><span className={r.status === 'BROKEN' ? 'popup-broken' : ''}>{r.status}{r.status === 'BROKEN' ? ' · DISRUPTED' : ''}</span><span>Load {r.current_load_g.toLocaleString()} / {r.capacity_g.toLocaleString()} g</span><small>{r.lat.toFixed(5)}, {r.lng.toFixed(5)}</small></div></Popup></Marker>)}
      {placedOrders.map(o => { const assignedRider = riders.find(r => r.id === o.assigned_rider_id); return <Marker key={`order-${o.id}`} position={[o.latitude as number, o.longitude as number]} icon={o.status === 'FAILED' ? failedIcon : ['UNASSIGNED', 'UNPLACED'].includes(o.status) ? unassignedIcon : deliveryIcon}><Popup><div className="map-popup"><strong>Order · {o.id.slice(0, 8)}</strong><span>{o.status} · {o.priority}</span><span>{o.weight_g.toLocaleString()} g</span><span>{assignedRider ? `Rider ${displayLabel(assignedRider.name)}` : o.assigned_rider_id ? `Rider ${o.assigned_rider_id.slice(0, 8)}` : 'Unassigned'}</span><small>{o.latitude!.toFixed(5)}, {o.longitude!.toFixed(5)}</small></div></Popup></Marker> })}
    </MapContainer>
    <div className="map-legend" aria-label="Map legend"><span><i className="legend-rider">R</i> Rider</span><span><i className="legend-broken">!</i> Disrupted</span><span><i className="legend-pickup">P</i> Pickup</span><span><i className="legend-delivery">D</i> Delivery</span><span><i className="legend-unassigned">D</i> Unassigned</span><span><i className="legend-failed">×</i> Failed</span></div>
  </div>
}
