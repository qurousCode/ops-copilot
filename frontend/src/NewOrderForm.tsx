import { useEffect, useRef, useState, type FormEvent } from 'react'
import { API } from './api'
import { displayLabel } from './components/displayLabel'
import SelectMenu from './components/SelectMenu'

type Pickup = { id: string; name: string; address: string; lat: number; lng: number }
type Candidate = {
  rider_id: string
  rider_name: string
  rider_status: string
  score: number
  pickup_distance_km: number
  delivery_distance_km: number | null
  active_order_count: number
  capacity_utilization_after: number
  explanation: string
}
type Preview = {
  assigned: boolean
  recommended_rider_id: string | null
  recommended_rider_name: string | null
  explanation: string
  candidates: Candidate[]
  rejected: { rider_id: string; reason: string }[]
}
type IntakeResult = {
  order: { id: string; status: string; customer_name?: string | null }
  assignment: Preview & {
    selected_rider_id: string | null
    selected_rider_name: string | null
    selection_method: string
  }
}

function newIdempotencyKey() {
  if (typeof globalThis.crypto.randomUUID === 'function') return globalThis.crypto.randomUUID()
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = [...bytes].map(value => value.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

async function readResponse<T>(response: Response): Promise<T> {
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data.error?.message || data.detail || `Request failed (${response.status})`)
  return data as T
}

export default function NewOrderForm({ pickups, onClose, onCreated }: {
  pickups: Pickup[]
  onClose: () => void
  onCreated: (result: IntakeResult) => void
}) {
  const [customerName, setCustomerName] = useState('')
  const [address, setAddress] = useState('')
  const [pickupId, setPickupId] = useState('')
  const [weight, setWeight] = useState('')
  const [priority, setPriority] = useState('NORMAL')
  const [latitude, setLatitude] = useState('')
  const [longitude, setLongitude] = useState('')
  const [overrideRiderId, setOverrideRiderId] = useState('')
  const [preview, setPreview] = useState<Preview | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [previewError, setPreviewError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const requestKey = useRef(newIdempotencyKey())

  useEffect(() => {
    const grams = Number(weight)
    const lat = latitude.trim() ? Number(latitude) : null
    const lng = longitude.trim() ? Number(longitude) : null
    if (!pickupId || !Number.isInteger(grams) || grams <= 0 || lat === null || lng === null) {
      setPreview(null)
      setPreviewLoading(false)
      setPreviewError('Enter a pickup source, positive package weight, and verified delivery coordinates to preview an assignment.')
      return
    }
    if (!Number.isFinite(lat) || lat < -90 || lat > 90 || !Number.isFinite(lng) || lng < -180 || lng > 180) {
      setPreview(null)
      setPreviewLoading(false)
      setPreviewError('Enter valid latitude and longitude values.')
      return
    }

    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      setPreviewLoading(true)
      setPreviewError('')
      fetch(`${API}/orders/assignment-preview`, {
        method: 'POST',
        credentials: 'include',
        signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          pickup_location_id: pickupId,
          weight_g: grams,
          priority,
          latitude: lat,
          longitude: lng,
        }),
      }).then(readResponse<Preview>).then(value => {
        setPreview(value)
        setPreviewError('')
        if (overrideRiderId && !value.candidates.some(candidate => candidate.rider_id === overrideRiderId)) {
          setOverrideRiderId('')
        }
      }).catch(reason => {
        if (reason instanceof DOMException && reason.name === 'AbortError') return
        setPreview(null)
        setPreviewError(reason instanceof Error ? reason.message : 'Could not preview rider assignment.')
      }).finally(() => setPreviewLoading(false))
    }, 220)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [pickupId, weight, priority, latitude, longitude, overrideRiderId])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    if (!pickupId) {
      setError('Choose a pickup source before creating the order.')
      return
    }
    if (latitude.trim() !== '' && longitude.trim() === '' || latitude.trim() === '' && longitude.trim() !== '') {
      setError('Enter both delivery coordinates, or leave both blank until the location is verified.')
      return
    }
    const lat = latitude.trim() ? Number(latitude) : null
    const lng = longitude.trim() ? Number(longitude) : null
    if (lat !== null && (!Number.isFinite(lat) || lat < -90 || lat > 90)) {
      setError('Latitude must be between -90 and 90.')
      return
    }
    if (lng !== null && (!Number.isFinite(lng) || lng < -180 || lng > 180)) {
      setError('Longitude must be between -180 and 180.')
      return
    }

    setSubmitting(true)
    try {
      const response = await fetch(`${API}/orders/intake`, {
        method: 'POST',
        credentials: 'include',
        headers: {
          'Content-Type': 'application/json',
          'Idempotency-Key': requestKey.current,
        },
        body: JSON.stringify({
          customer_name: customerName.trim(),
          raw_address: address.trim(),
          pickup_location_id: pickupId,
          weight_g: Number(weight),
          priority,
          latitude: lat,
          longitude: lng,
          selected_rider_id: overrideRiderId || null,
        }),
      })
      onCreated(await readResponse<IntakeResult>(response))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not create the order. Please retry.')
    } finally { setSubmitting(false) }
  }

  return <div className="dialog-backdrop">
    <section className="dialog-panel new-order-dialog" role="dialog" aria-modal="true" aria-labelledby="new-order-title">
      <div className="section-title"><div><p className="eyebrow">DISPATCH INTAKE</p><h2 id="new-order-title">Create a new order</h2></div><button className="secondary" type="button" disabled={submitting} onClick={onClose}>Close</button></div>
      <p className="dialog-intro">Enter the customer and package details. Assignments use current rider locations, workload, and bag capacity.</p>
      {error && <div className="notice" role="alert">{error}</div>}
      <form className="new-order-form" onSubmit={event => void submit(event)}>
        <label>Customer name <span>Required</span><input aria-label="Customer name" required maxLength={200} value={customerName} onChange={event => setCustomerName(event.target.value)} autoComplete="name" /></label>
        <label>Delivery address <span>Required</span><textarea aria-label="Delivery address" required maxLength={2000} rows={3} value={address} onChange={event => setAddress(event.target.value)} /></label>
        <label>Pickup source <span>Required</span><SelectMenu aria-label="Pickup source" required value={pickupId} onChange={event => setPickupId(event.target.value)}><option value="">Select a configured pickup source</option>{pickups.map(pickup => <option key={pickup.id} value={pickup.id}>{displayLabel(pickup.name)} · {displayLabel(pickup.address)}</option>)}</SelectMenu></label>
        <div className="new-order-fields">
          <label>Package weight (grams) <span>Required</span><input aria-label="Package weight (grams)" type="number" required min="1" step="1" value={weight} onChange={event => setWeight(event.target.value)} /></label>
          <label>Priority <span>Required</span><SelectMenu aria-label="Priority" value={priority} onChange={event => setPriority(event.target.value)}><option value="HIGH">High</option><option value="NORMAL">Normal</option><option value="LOW">Low</option></SelectMenu></label>
        </div>
        <fieldset className="coordinate-fields"><legend>Verified delivery coordinates <small>Optional</small></legend><p>Leave blank if unknown. Without verified coordinates the order stays UNPLACED for address review and will not be assigned yet.</p><div className="new-order-fields"><label>Latitude<input aria-label="Delivery latitude" type="number" min="-90" max="90" step="any" value={latitude} onChange={event => setLatitude(event.target.value)} /></label><label>Longitude<input aria-label="Delivery longitude" type="number" min="-180" max="180" step="any" value={longitude} onChange={event => setLongitude(event.target.value)} /></label></div></fieldset>

        <section className="assignment-preview" aria-live="polite">
          <p className="eyebrow">ASSIGNMENT PREVIEW</p>
          {previewLoading ? <p>Checking current rider locations, active orders, and capacity…</p> : preview?.assigned ? <>
            <p><strong>Auto selected: {displayLabel(preview.recommended_rider_name || '')}</strong></p>
            <p>{displayLabel(preview.explanation)}</p>
            <label>Change rider <SelectMenu aria-label="Assignment rider override" value={overrideRiderId} onChange={event => setOverrideRiderId(event.target.value)}><option value="">Use automatic selection</option>{preview.candidates.map(candidate => <option key={candidate.rider_id} value={candidate.rider_id}>{displayLabel(candidate.rider_name)} · {candidate.pickup_distance_km.toFixed(2)} km to pickup · {candidate.active_order_count} active · {Math.round(candidate.capacity_utilization_after * 100)}% capacity</option>)}</SelectMenu></label>
            {overrideRiderId && <small>The dispatcher-selected rider must still pass the backend availability and capacity checks at submission.</small>}
          </> : <p>{displayLabel(previewError || preview?.explanation || 'Enter order details and verified coordinates to see eligible riders.')}</p>}
        </section>
        {preview && !preview.assigned && preview.rejected.length > 0 && <ul className="candidate-rejections">{preview.rejected.map(item => <li key={item.rider_id}>{displayLabel(item.reason)}</li>)}</ul>}
        <div className="dialog-actions"><button className="secondary" type="button" disabled={submitting} onClick={onClose}>Cancel</button><button className="primary" type="submit" disabled={submitting || pickups.length === 0}>{submitting ? 'Creating order…' : 'Create order'}</button></div>
      </form>
    </section>
  </div>
}
