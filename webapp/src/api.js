const BASE = ''

function headers() {
  const initData = window.Telegram?.WebApp?.initData || ''
  return {
    'Content-Type': 'application/json',
    'X-Init-Data': initData,
  }
}

// Small in-memory GET cache: de-duplicates in-flight requests and reuses a
// successful result for `ttl` ms. Failures are never cached. Never use this
// for anything that consumes quota (vehicle lookup).
const _getCache = new Map() // key -> { ts, data, promise }
function cachedGet(key, ttl, load) {
  const hit = _getCache.get(key)
  if (hit) {
    if (hit.promise) return hit.promise
    if (Date.now() - hit.ts < ttl) return Promise.resolve(hit.data)
  }
  const promise = load().then(
    (data) => { _getCache.set(key, { ts: Date.now(), data }); return data },
    (err) => { _getCache.delete(key); throw err },
  )
  _getCache.set(key, { promise })
  return promise
}

const TTL_PUBLIC = 30 * 1000      // packages / banners / products / payment methods
const TTL_USER = 10 * 1000        // /api/user (dedupes bursts across screens)
const TTL_REFERENCE = 10 * 60 * 1000 // makes / models

export function fetchPackages() {
  return cachedGet('packages', TTL_PUBLIC, async () => {
    const r = await fetch(`${BASE}/api/packages`)
    if (!r.ok) throw new Error('Failed to load packages')
    return r.json()
  })
}

export async function fetchVersion() {
  const r = await fetch(`${BASE}/api/version`, { cache: 'no-store' })
  if (!r.ok) throw new Error('Failed to load version')
  return r.json()
}

export function fetchPaymentMethods() {
  return cachedGet('payment-methods', TTL_PUBLIC, async () => {
    const r = await fetch(`${BASE}/api/payment-methods`)
    if (!r.ok) throw new Error('Failed to load payment methods')
    return r.json()
  })
}

export function fetchUser() {
  return cachedGet('user', TTL_USER, async () => {
    const r = await fetch(`${BASE}/api/user`, { headers: headers() })
    if (!r.ok) throw new Error('Auth failed')
    return r.json()
  })
}

export async function fetchUserOrders() {
  const r = await fetch(`${BASE}/api/user/orders`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function initiatePayment(packageId, quantity = 1, intentOnly = false) {
  const r = await fetch(`${BASE}/api/payment/initiate`, {
    method: 'POST',
    headers: headers(),
    body: JSON.stringify({ package_id: packageId, quantity, intent_only: intentOnly }),
  })
  if (!r.ok) throw new Error('Payment init failed')
  return r.json()
}

export async function initiateProductPayment(productId, quantity = 1, intentOnly = false) {
  const r = await fetch(`${BASE}/api/payment/initiate`, {
    method: 'POST',
    headers: headers(),
    body: JSON.stringify({ product_id: productId, quantity, intent_only: intentOnly }),
  })
  if (!r.ok) throw new Error('Payment init failed')
  return r.json()
}

export function promotePayment(ref) {
  fetch(`${BASE}/api/payment/promote`, {
    method: 'POST',
    headers: headers(),
    body: JSON.stringify({ ref }),
  }).catch(() => {})
}

export function fetchProducts() {
  return cachedGet('products', TTL_PUBLIC, async () => {
    const r = await fetch(`${BASE}/api/products`)
    if (!r.ok) throw new Error('Failed to load products')
    return r.json()
  })
}

export function fetchBanners(page) {
  const url = page ? `${BASE}/api/banners?page=${encodeURIComponent(page)}` : `${BASE}/api/banners`
  return cachedGet(`banners:${page || ''}`, TTL_PUBLIC, async () => {
    const r = await fetch(url)
    if (!r.ok) throw new Error('Failed to load banners')
    return r.json()
  })
}

export async function fetchVehicle(plate) {
  let r
  try {
    r = await fetch(`${BASE}/api/vehicle/${plate}`, { headers: headers(), cache: 'no-store' })
  } catch {
    // fetch() itself threw — offline / DNS / connection refused, not an HTTP response
    throw new Error('NETWORK_ERROR')
  }
  if (r.status === 403) {
    const detail = await r.json().then(d => d?.detail).catch(() => '')
    throw new Error(detail === 'consent_required' || detail === 'start_required'
      ? 'CONSENT_REQUIRED' : 'QUOTA_EXCEEDED')
  }
  if (r.status === 404) throw new Error('NOT_FOUND')
  if (r.status === 503) throw new Error('MAINTENANCE')
  if (!r.ok) throw new Error('SERVER_ERROR')
  return r.json()
}

// Vehicle comparison (open to all users). NOT cached: every successful call consumes a search.
export async function fetchCompare(plate, other) {
  let r
  try {
    r = await fetch(
      `${BASE}/api/vehicle/${encodeURIComponent(plate)}/compare/${encodeURIComponent(other)}`,
      { headers: headers(), cache: 'no-store' },
    )
  } catch {
    throw new Error('NETWORK_ERROR')
  }
  if (!r.ok) {
    let detail = ''
    try { const j = await r.json(); detail = typeof j?.detail === 'string' ? j.detail : '' } catch { /* not JSON */ }
    if (r.status === 403) throw new Error('QUOTA_EXCEEDED')
    if (r.status === 404) throw new Error('NOT_FOUND')
    if (r.status === 400) throw new Error(detail === 'same_plate' ? 'SAME_PLATE' : 'BAD_REQUEST')
    if (r.status === 503) throw new Error('MAINTENANCE')
    if (r.status === 502) throw new Error('REGISTRY_UNAVAILABLE')
    throw new Error('SERVER_ERROR')
  }
  return r.json()
}

// Admin
export async function adminFetchStats() {
  const r = await fetch(`${BASE}/api/admin/stats`, { headers: headers() })
  if (!r.ok) throw new Error('Unauthorized')
  return r.json()
}

// Levi Yitzhak price list, Levi-vs-Yad2 comparison and registered insurer (admin tab + report cards)
async function apiCall(path, method = 'GET', body) {
  const r = await fetch(`${BASE}${path}`, {
    method, headers: headers(), body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = await r.json().catch(() => ({}))
  if (!r.ok) {
    const err = new Error(typeof data.detail === 'string' ? data.detail : `שגיאה ${r.status}`)
    err.status = r.status
    err.authExpired = r.status === 401 && String(data.detail || '').startsWith('levi_auth')
    throw err
  }
  return data
}
export const adminLeviStatus = () => apiCall('/api/levi/status')
export const adminLeviSendSms = (phone) => apiCall('/api/levi/send-sms', 'POST', { phone })
export const adminLeviValidate = (code) => apiCall('/api/levi/validate', 'POST', { code })
export const adminLeviLookup = (plate) => apiCall('/api/levi/lookup', 'POST', { plate })
export const adminLeviLogout = () => apiCall('/api/levi/logout', 'POST')
export const fetchLeviOwners = () => apiCall('/api/levi/owners')
export const fetchVehicleLevi = (plate) => apiCall(`/api/vehicle/${encodeURIComponent(plate)}/levi`)
export const calcVehicleLevi = (plate, km, ownerIds) =>
  apiCall(`/api/vehicle/${encodeURIComponent(plate)}/levi/calc`, 'POST', { km, owner_ids: ownerIds })
export const fetchVehicleInsurance = (plate) => apiCall(`/api/vehicle/${encodeURIComponent(plate)}/insurance`)

export async function adminFetchUsers() {
  const r = await fetch(`${BASE}/api/admin/users`, { headers: headers() })
  if (!r.ok) throw new Error('Unauthorized')
  return r.json()
}

export async function adminFetchSettings() {
  const r = await fetch(`${BASE}/api/admin/settings`, { headers: headers() })
  if (!r.ok) throw new Error('Unauthorized')
  return r.json()
}

export async function adminUpdateSettings(data) {
  const r = await fetch(`${BASE}/api/admin/settings`, {
    method: 'POST',
    headers: headers(),
    body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error('Update failed')
  return r.json()
}

export async function adminFetchPackages() {
  const r = await fetch(`${BASE}/api/admin/packages`, { headers: headers() })
  if (!r.ok) throw new Error('Unauthorized')
  return r.json()
}

export async function adminAddPackage(data) {
  const r = await fetch(`${BASE}/api/admin/packages`, {
    method: 'POST',
    headers: headers(),
    body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminUpdatePackage(id, data) {
  const r = await fetch(`${BASE}/api/admin/packages/${id}`, {
    method: 'PUT',
    headers: headers(),
    body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminDeletePackage(id) {
  const r = await fetch(`${BASE}/api/admin/packages/${id}`, {
    method: 'DELETE',
    headers: headers(),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminReorderPackages(order) {
  const r = await fetch(`${BASE}/api/admin/packages/reorder`, {
    method: 'PUT',
    headers: headers(),
    body: JSON.stringify({ order }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminFetchGrants() {
  const r = await fetch(`${BASE}/api/admin/grants`, { headers: headers() })
  if (!r.ok) throw new Error('Unauthorized')
  return r.json()
}

export async function adminAddGrant(data) {
  const r = await fetch(`${BASE}/api/admin/grants`, {
    method: 'POST',
    headers: headers(),
    body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminUpdateGrant(id, data) {
  const r = await fetch(`${BASE}/api/admin/grants/${id}`, {
    method: 'PUT',
    headers: headers(),
    body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminDeleteGrant(id) {
  const r = await fetch(`${BASE}/api/admin/grants/${id}`, {
    method: 'DELETE',
    headers: headers(),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminReorderGrants(order) {
  const r = await fetch(`${BASE}/api/admin/grants/reorder`, {
    method: 'PUT',
    headers: headers(),
    body: JSON.stringify({ order }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminRevokeSubscription(userId) {
  const r = await fetch(`${BASE}/api/admin/users/${userId}/revoke-subscription`, {
    method: 'POST',
    headers: headers(),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminGrantUser(userId, searches, planId = null) {
  const r = await fetch(`${BASE}/api/admin/users/${userId}/grant`, {
    method: 'POST',
    headers: headers(),
    body: JSON.stringify({ searches, plan_id: planId || null }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminSetWatchQuota(userId, watchQuota) {
  const r = await fetch(`${BASE}/api/admin/users/${userId}/watch-quota`, {
    method: 'POST',
    headers: headers(),
    body: JSON.stringify({ watch_quota: watchQuota }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function fetchSearchHistory() {
  const r = await fetch(`${BASE}/api/user/history`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Tickets (user)
export async function uploadTicketImage(file) {
  const form = new FormData()
  form.append('file', file)
  const h = headers()
  delete h['Content-Type']   // let the browser set the multipart boundary
  const r = await fetch(`${BASE}/api/tickets/upload`, { method: 'POST', headers: h, body: form })
  if (!r.ok) throw new Error(r.status === 413 ? 'TOO_LARGE' : 'Upload failed')
  return r.json()
}

export async function createTicket(subject, message, image_url = '') {
  const r = await fetch(`${BASE}/api/tickets`, {
    method: 'POST',
    headers: headers(),
    body: JSON.stringify({ subject, message, image_url }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function fetchMyTickets() {
  const r = await fetch(`${BASE}/api/tickets`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function fetchTicket(id) {
  const r = await fetch(`${BASE}/api/tickets/${id}`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function replyTicket(id, message, image_url = '') {
  const r = await fetch(`${BASE}/api/tickets/${id}/reply`, {
    method: 'POST',
    headers: headers(),
    body: JSON.stringify({ message, image_url }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Tickets (admin)
export async function adminFetchTickets(status) {
  const url = status ? `${BASE}/api/admin/tickets?status=${status}` : `${BASE}/api/admin/tickets`
  const r = await fetch(url, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminFetchTicket(id) {
  const r = await fetch(`${BASE}/api/admin/tickets/${id}`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminReplyTicket(id, message, image_url = '') {
  const r = await fetch(`${BASE}/api/admin/tickets/${id}/reply`, {
    method: 'POST',
    headers: headers(),
    body: JSON.stringify({ message, image_url }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminUpdateTicketStatus(id, status) {
  const r = await fetch(`${BASE}/api/admin/tickets/${id}/status`, {
    method: 'PATCH',
    headers: headers(),
    body: JSON.stringify({ status }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// PayPal transactions admin
export async function adminFetchPaypalTransactions() {
  const r = await fetch(`${BASE}/api/admin/paypal/transactions`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Payments admin
export async function adminFetchPayments() {
  const r = await fetch(`${BASE}/api/admin/payments`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminApprovePayment(ref) {
  const r = await fetch(`${BASE}/api/admin/payments/${ref}/approve`, { method: 'POST', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminDeclinePayment(ref) {
  const r = await fetch(`${BASE}/api/admin/payments/${ref}/decline`, { method: 'POST', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminOrderApprove(ref) {
  const r = await fetch(`${BASE}/api/admin/orders/${ref}/approve`, { method: 'POST', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminOrderCancel(ref) {
  const r = await fetch(`${BASE}/api/admin/orders/${ref}/cancel`, { method: 'POST', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminDeliverOrder(ref, content) {
  const r = await fetch(`${BASE}/api/admin/orders/${ref}/deliver`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ content }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Manual digital products (admin)
export async function adminFetchProducts() {
  const r = await fetch(`${BASE}/api/admin/products`, { headers: headers() })
  if (!r.ok) throw new Error('Unauthorized')
  return r.json()
}

export async function adminAddProduct(data) {
  const r = await fetch(`${BASE}/api/admin/products`, {
    method: 'POST', headers: headers(), body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminUpdateProduct(id, data) {
  const r = await fetch(`${BASE}/api/admin/products/${id}`, {
    method: 'PUT', headers: headers(), body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminDeleteProduct(id) {
  const r = await fetch(`${BASE}/api/admin/products/${id}`, { method: 'DELETE', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminUploadProductStock(id, text) {
  const r = await fetch(`${BASE}/api/admin/products/${id}/stock`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ text }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminFetchProductStock(id) {
  const r = await fetch(`${BASE}/api/admin/products/${id}/stock`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminDeleteProductStockUnit(productId, unitId) {
  const r = await fetch(`${BASE}/api/admin/products/${productId}/stock/${unitId}`, {
    method: 'DELETE', headers: headers(),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Home-page banners (admin)
export async function adminFetchBanners() {
  const r = await fetch(`${BASE}/api/admin/banners`, { headers: headers() })
  if (!r.ok) throw new Error('Unauthorized')
  return r.json()
}

export async function adminAddBanner(data) {
  const r = await fetch(`${BASE}/api/admin/banners`, {
    method: 'POST', headers: headers(), body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminUpdateBanner(id, data) {
  const r = await fetch(`${BASE}/api/admin/banners/${id}`, {
    method: 'PUT', headers: headers(), body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminDeleteBanner(id) {
  const r = await fetch(`${BASE}/api/admin/banners/${id}`, { method: 'DELETE', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminReorderBanners(order) {
  const r = await fetch(`${BASE}/api/admin/banners/reorder`, {
    method: 'PUT', headers: headers(), body: JSON.stringify({ order }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Codes admin
export async function adminFetchCodes() {
  const r = await fetch(`${BASE}/api/admin/codes`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminCreateCode(data) {
  const r = await fetch(`${BASE}/api/admin/codes`, {
    method: 'POST', headers: headers(), body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminDeleteCode(code) {
  const r = await fetch(`${BASE}/api/admin/codes/${code}`, { method: 'DELETE', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Broadcast
export async function adminFetchBroadcastHistory() {
  const r = await fetch(`${BASE}/api/admin/broadcast/history`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminBroadcast(message, image_b64 = '', send_at = null) {
  const r = await fetch(`${BASE}/api/admin/broadcast`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ message, image_b64, ...(send_at ? { send_at } : {}) }),
  })
  if (!r.ok) {
    let detail = ''
    try { detail = (await r.json()).detail || '' } catch { /* ignore */ }
    throw new Error(detail || 'Failed')
  }
  return r.json()
}

export async function adminFetchScheduledBroadcasts() {
  const r = await fetch(`${BASE}/api/admin/broadcast/scheduled`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminCancelScheduledBroadcast(id) {
  const r = await fetch(`${BASE}/api/admin/broadcast/scheduled/${id}`, { method: 'DELETE', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Block/unblock
export async function adminToggleBlock(userId) {
  const r = await fetch(`${BASE}/api/admin/users/${userId}/block`, { method: 'POST', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminToggleBroadcastConsent(userId) {
  const r = await fetch(`${BASE}/api/admin/users/${userId}/broadcast-consent`, { method: 'POST', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Direct message to user
export async function adminSendUserMessage(userId, message) {
  const r = await fetch(`${BASE}/api/admin/users/${userId}/message`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ message }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// All referrals (admin view)
export async function adminFetchAllReferrals() {
  const r = await fetch(`${BASE}/api/admin/referrals`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// User referral history (admin view)
export async function adminFetchUserReferrals(userId) {
  const r = await fetch(`${BASE}/api/admin/users/${userId}/referrals`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// User search history (admin view)
export async function adminFetchUserHistory(userId) {
  const r = await fetch(`${BASE}/api/admin/users/${userId}/history`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// System messages sent to user (admin view)
export async function adminFetchUserSentMessages(userId) {
  const r = await fetch(`${BASE}/api/admin/users/${userId}/sent-messages`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminFetchUserTickets(userId) {
  const r = await fetch(`${BASE}/api/admin/users/${userId}/tickets`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Upload logo image (admin)
export async function adminUploadLogo(file) {
  const form = new FormData()
  form.append('file', file)
  const r = await fetch(`${BASE}/api/admin/upload-logo`, { method: 'POST', headers: headers(), body: form })
  if (!r.ok) throw new Error('Upload failed')
  return r.json()
}

// Payment methods (admin)
export async function adminFetchPaymentMethods() {
  const r = await fetch(`${BASE}/api/admin/payment-methods`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminAddPaymentMethod(name, logo_url, payment_url, requires_manual_approval = true) {
  const r = await fetch(`${BASE}/api/admin/payment-methods`, {
    method: 'POST', headers: { ...headers(), 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, logo_url, payment_url, requires_manual_approval }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminUpdatePaymentMethod(id, data) {
  const r = await fetch(`${BASE}/api/admin/payment-methods/${id}`, {
    method: 'PUT', headers: { ...headers(), 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminDeletePaymentMethod(id) {
  const r = await fetch(`${BASE}/api/admin/payment-methods/${id}`, { method: 'DELETE', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Referral info for current user
export async function fetchReferral() {
  const r = await fetch(`${BASE}/api/user/referral`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// List of users referred by current user
export async function fetchReferrals() {
  const r = await fetch(`${BASE}/api/user/referrals`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Irreversible admin maintenance (test-data cleanup); `confirm` is the server-side safety word.
export async function adminMaintenance(action, confirm) {
  const r = await fetch(`${BASE}/api/admin/maintenance/${action}`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ confirm }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Gift searches to all users
export async function adminGiftAll(searches, message, image_b64 = '', gift_type = 'days', plan_id = null, notify_only = false) {
  const r = await fetch(`${BASE}/api/admin/gift-all`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ searches, message, image_b64, gift_type, plan_id, notify_only }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Unreachable users (blocked the bot / deleted account)
export async function adminFetchUnreachable() {
  const r = await fetch(`${BASE}/api/admin/unreachable`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminProbeUnreachable() {
  const r = await fetch(`${BASE}/api/admin/unreachable/probe`, { method: 'POST', headers: headers(), body: '{}' })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminDeleteUnreachable(user_ids) {
  const r = await fetch(`${BASE}/api/admin/unreachable/delete`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ user_ids, confirm: 'DELETE' }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Activity log
export async function adminFetchActivity(limit = 100) {
  const r = await fetch(`${BASE}/api/admin/activity?limit=${limit}`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Market price (user)
// Client-side cache + in-flight de-dupe for market-price lookups. Each
// GarageCard fetches its own plate's price independently, and ReportPage
// fetches on every visit — without this, revisiting the garage/report
// screen re-issues a full round-trip per plate even though the backend
// already has it cached, and two components requesting the same plate at
// once would fire two identical requests.
const _marketPriceCache    = new Map() // plate -> { data, ts }
const _marketPriceInFlight = new Map() // plate -> Promise
const MARKET_PRICE_TTL_MS  = 5 * 60 * 1000 // 5 minutes

export async function fetchSaleAd(plate) {
  const r = await fetch(`${BASE}/api/vehicle/${plate}/sale-ad`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function fetchMarketPrice(plate) {
  const cached = _marketPriceCache.get(plate)
  if (cached && Date.now() - cached.ts < MARKET_PRICE_TTL_MS) return cached.data

  if (_marketPriceInFlight.has(plate)) return _marketPriceInFlight.get(plate)

  const promise = (async () => {
    const r = await fetch(`${BASE}/api/vehicle/${encodeURIComponent(plate)}/market-price`, { headers: headers() })
    if (!r.ok) return null
    const data = await r.json()
    _marketPriceCache.set(plate, { data, ts: Date.now() })
    return data
  })()
  _marketPriceInFlight.set(plate, promise)
  try {
    return await promise
  } finally {
    _marketPriceInFlight.delete(plate)
  }
}

// Garage ("רכבים שקניתי")
function garageErrorDetail(e) {
  if (typeof e.detail === 'string') return e.detail
  if (e.detail) { try { return JSON.stringify(e.detail) } catch { /* fall through */ } }
  return 'Failed'
}

export async function fetchGarage() {
  const r = await fetch(`${BASE}/api/user/garage`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function checkGarage(plate) {
  const r = await fetch(`${BASE}/api/user/garage/check/${encodeURIComponent(plate)}`, { headers: headers() })
  if (!r.ok) return null
  const d = await r.json()
  return d && d.id ? d : null
}

export async function addToGarage(data) {
  const r = await fetch(`${BASE}/api/user/garage`, {
    method: 'POST', headers: headers(), body: JSON.stringify(data),
  })
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(garageErrorDetail(e)) }
  return r.json()
}

export async function sellFromGarage(id, salePrice) {
  const r = await fetch(`${BASE}/api/user/garage/${id}/sell`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ sale_price: salePrice }),
  })
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(garageErrorDetail(e)) }
  return r.json()
}

export async function updateGarageItem(id, data) {
  const r = await fetch(`${BASE}/api/user/garage/${id}`, {
    method: 'PATCH', headers: headers(), body: JSON.stringify(data),
  })
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(garageErrorDetail(e)) }
  return r.json()
}

export async function deleteGarageItem(id) {
  const r = await fetch(`${BASE}/api/user/garage/${id}`, { method: 'DELETE', headers: headers() })
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(garageErrorDetail(e)) }
  return r.json()
}

export async function addGarageExpense(id, description, amount) {
  const r = await fetch(`${BASE}/api/user/garage/${id}/expenses`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ description, amount }),
  })
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(garageErrorDetail(e)) }
  return r.json()
}

export async function deleteGarageExpense(id, expenseId) {
  const r = await fetch(`${BASE}/api/user/garage/${id}/expenses/${expenseId}`, { method: 'DELETE', headers: headers() })
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(garageErrorDetail(e)) }
  return r.json()
}

export async function fetchNote(plate) {
  const r = await fetch(`${BASE}/api/notes/${encodeURIComponent(plate)}`, { headers: headers() })
  if (!r.ok) return ''
  const d = await r.json()
  return d.note || ''
}

export async function saveNote(plate, note) {
  await fetch(`${BASE}/api/notes/${encodeURIComponent(plate)}`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ note }),
  })
}

export async function requestPdfReport(plate) {
  const r = await fetch(`${BASE}/api/vehicle/${encodeURIComponent(plate)}/pdf`, { headers: headers() })
  if (!r.ok) throw new Error('PDF not available')
  return r.json()
}

// Groups admin
export async function adminFetchGroups() {
  const r = await fetch(`${BASE}/api/admin/groups`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminCreateGroup(name) {
  const r = await fetch(`${BASE}/api/admin/groups`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ name }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminDeleteGroup(id) {
  const r = await fetch(`${BASE}/api/admin/groups/${id}`, {
    method: 'DELETE', headers: headers(),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminAddGroupMember(groupId, userId) {
  const r = await fetch(`${BASE}/api/admin/groups/${groupId}/members`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ user_id: userId }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export async function adminRemoveGroupMember(groupId, userId) {
  const r = await fetch(`${BASE}/api/admin/groups/${groupId}/members/${userId}`, {
    method: 'DELETE', headers: headers(),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Market price (admin)
// Yad2 Watch reference data
export function fetchWatchMakes() {
  return cachedGet('watch-makes', TTL_REFERENCE, async () => {
    const r = await fetch(`${BASE}/api/watches/makes`, { headers: headers() })
    if (!r.ok) throw new Error('Failed')
    return r.json()
  })
}
export function fetchWatchModels(make) {
  return cachedGet(`watch-models:${make}`, TTL_REFERENCE, async () => {
    const r = await fetch(`${BASE}/api/watches/models?make=${encodeURIComponent(make)}`, { headers: headers() })
    if (!r.ok) throw new Error('Failed')
    return r.json()
  })
}

// Yad2 Watches (user)
export async function fetchUserWatches() {
  const r = await fetch(`${BASE}/api/user/watches`, { headers: headers() })
  if (r.status === 403) throw new Error('FORBIDDEN')
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function createUserWatch(data) {
  const r = await fetch(`${BASE}/api/user/watches`, {
    method: 'POST', headers: headers(), body: JSON.stringify(data),
  })
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(e.detail || 'Failed') }
  return r.json()
}
export async function deleteUserWatch(id) {
  const r = await fetch(`${BASE}/api/user/watches/${id}`, { method: 'DELETE', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function toggleUserWatch(id) {
  const r = await fetch(`${BASE}/api/user/watches/${id}/toggle`, { method: 'PATCH', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Plate watches (follow one vehicle)
export async function fetchPlateWatches() {
  const r = await fetch(`${BASE}/api/user/plate-watches`, { headers: headers() })
  if (r.status === 403) throw new Error('FORBIDDEN')
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function createPlateWatch(plate) {
  const r = await fetch(`${BASE}/api/user/plate-watches`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ plate: String(plate) }),
  })
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(e.detail || 'Failed') }
  return r.json()
}
export async function deletePlateWatch(id) {
  const r = await fetch(`${BASE}/api/user/plate-watches/${id}`, { method: 'DELETE', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// Yad2 Watches (admin)
export async function adminFetchWatches() {
  const r = await fetch(`${BASE}/api/admin/watches`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminCreateWatch(data) {
  const r = await fetch(`${BASE}/api/admin/watches`, {
    method: 'POST', headers: headers(), body: JSON.stringify(data),
  })
  if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(e.detail || 'Failed') }
  return r.json()
}
export async function adminDeleteWatch(id) {
  const r = await fetch(`${BASE}/api/admin/watches/${id}`, { method: 'DELETE', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminToggleWatch(id) {
  const r = await fetch(`${BASE}/api/admin/watches/${id}/toggle`, { method: 'PATCH', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminWatchMakes() {
  const r = await fetch(`${BASE}/api/admin/watches/makes`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminWatchModels(make) {
  const r = await fetch(`${BASE}/api/admin/watches/models?make=${encodeURIComponent(make)}`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function adminWatchPreview(make, model, year) {
  let url = `${BASE}/api/admin/watches/preview?make=${encodeURIComponent(make)}`
  if (model) url += `&model=${encodeURIComponent(model)}`
  if (year)  url += `&year=${year}`
  const r = await fetch(url, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

export function clearUserCache() {
  _getCache.delete('user')
}

export async function deleteMyAccount() {
  const r = await fetch(`${BASE}/api/user/account`, {
    method: 'DELETE', headers: headers(), body: JSON.stringify({ confirm: 'DELETE' }),
  })
  if (!r.ok) throw new Error('Failed')
  clearUserCache()
  return r.json()
}

export async function approveConsent() {
  const r = await fetch(`${BASE}/api/user/consent`, { method: 'POST', headers: headers() })
  if (!r.ok) throw new Error('Failed')
  clearUserCache()
  return r.json()
}

// Report component order / visibility (set by the admin, public read)
export function fetchReportLayout() {
  return cachedGet('report-layout', TTL_PUBLIC, async () => {
    const r = await fetch(`${BASE}/api/report-layout`)
    if (!r.ok) throw new Error('Failed')
    return r.json()
  })
}

export async function adminFetchReportLayout() {
  const r = await fetch(`${BASE}/api/admin/report-layout`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json() // { layout, defaults, components }
}

export async function adminSaveReportLayout(layout) {
  const r = await fetch(`${BASE}/api/admin/report-layout`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ summary: layout.summary, full: layout.full }),
  })
  if (!r.ok) throw new Error('Failed')
  _getCache.delete('report-layout')
  return r.json()
}

export async function adminResetReportLayout() {
  const r = await fetch(`${BASE}/api/admin/report-layout`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ reset: true }),
  })
  if (!r.ok) throw new Error('Failed')
  _getCache.delete('report-layout')
  return r.json()
}

// Subscription plans an admin can pick for a benefit / code / gift (active unlimited packages)
export async function adminFetchPlans() {
  const r = await fetch(`${BASE}/api/admin/plans`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}

// ── Crypto payments (Binance Pay / USDT TRC20, detected automatically) ──
export async function fetchCryptoOptions() {
  const r = await fetch(`${BASE}/api/payment/crypto/options`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function startCryptoPayment(ref, method) {
  const r = await fetch(`${BASE}/api/payment/crypto/start`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ ref, method }),
  })
  if (!r.ok) {
    let code = 'failed'
    try { code = (await r.json()).detail || code } catch { /* keep default */ }
    throw new Error(code)
  }
  return r.json()
}
export async function verifyCryptoPayment(ref, txId) {
  const r = await fetch(`${BASE}/api/payment/crypto/verify`, {
    method: 'POST', headers: headers(), body: JSON.stringify({ ref, tx_id: txId }),
  })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export async function fetchCryptoStatus(ref) {
  const r = await fetch(`${BASE}/api/payment/crypto/${encodeURIComponent(ref)}`, { headers: headers(), cache: 'no-store' })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
export function refreshUserCache() { _getCache.delete('user') }
export async function adminFetchCryptoPayments() {
  const r = await fetch(`${BASE}/api/admin/crypto/payments`, { headers: headers() })
  if (!r.ok) throw new Error('Failed')
  return r.json()
}
