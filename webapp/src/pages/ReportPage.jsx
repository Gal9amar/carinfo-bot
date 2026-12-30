import { useState, useEffect, Fragment } from 'react'
import { fetchVehicle, fetchMarketPrice, requestPdfReport, fetchNote, saveNote, createUserWatch, fetchUserWatches, checkGarage, addToGarage, fetchPlateWatches, createPlateWatch, fetchSaleAd } from '../api.js'
import { MAKE_EN, MODEL_EN } from '../vehicleNames.js'
import LicensePlate from '../components/LicensePlate.jsx'
import BackButton from '../components/BackButton.jsx'
import PageBanners from '../components/PageBanners.jsx'
import VehicleLookupLoader from '../components/VehicleLookupLoader.jsx'
import CompareCard from '../components/CompareCard.jsx'
import LeviCard from '../components/LeviCard.jsx'
import InsuranceCard from '../components/InsuranceCard.jsx'
import PremiumLock from '../components/PremiumLock.jsx'
import PremiumHeader from '../components/PremiumHeader.jsx'
import { getMarketStats } from '../utils/marketPrice.js'
import { fmtDate, testStatus } from '../utils/time.js'
import { useReportLayout } from '../utils/reportLayout.js'

// ── helpers ──────────────────────────────────────────────────────────────────

function yn(v) {
  if (v === null || v === undefined) return null
  const s = String(v).trim().toUpperCase()
  if (s === '' || s === 'NONE' || s === 'NAN') return null
  if (['1', 'Y', 'YES', 'TRUE'].includes(s)) return '✅ כן'
  if (['0', 'N', 'NO', 'FALSE'].includes(s)) return '❌ לא'
  return String(v)
}

function fmtBaalutDt(dt) {
  try {
    const s = String(dt)
    const months = ['', 'ינואר', 'פברואר', 'מרץ', 'אפריל', 'מאי', 'יוני',
      'יולי', 'אוגוסט', 'ספטמבר', 'אוקטובר', 'נובמבר', 'דצמבר']
    return `${months[parseInt(s.substring(4, 6))]} ${s.substring(0, 4)}`
  } catch { return String(dt) }
}

function fmtNum(v) {
  if (v === null || v === undefined || v === '') return null
  try { return Number(v).toLocaleString('he-IL') }
  catch { return String(v) }
}

function row(label, value) {
  if (value === null || value === undefined || value === '') return ''
  return `• ${label}: ${String(value)}\n`
}

function buildFullText(record, ownership) {
  const w = record._wltp || {}
  const recalls = record._recalls || []
  const recallsByPlate = record._recalls_by_plate
  const plate = record.mispar_rechev || ''
  const make = record.tozeret_nm || ''
  const model = record.kinuy_mishari || record.degem_nm || ''
  const year = record.shnat_yitzur || ''
  const color = record.tzeva_rechev || ''
  const km = record.kilometer_test_aharon
  const baalut = record.baalut || ''
  const kmStr = km ? Number(km).toLocaleString('he-IL') : 'לא ידוע'
  const testStr = testStatus(record.tokef_dt) || 'לא ידוע'

  const flags = []
  if (record._scrapped_dt) flags.push('🚨 רכב גרוטאה — אינו רשאי לנסוע על הכביש')
  if (String(record.shinui_mivne_ind || '').trim() === '1') flags.push('⚠️ שינוי מבנה רשום')
  if (record._inactive_no_degem) flags.push('⚠️ רישום לא פעיל ללא קוד דגם')
  else if (record._inactive_registry || record._was_rental) flags.push('⚠️ רשום במאגר רכב לא פעיל')
  if (record._personal_import) flags.push('📦 רכב יבוא אישי')

  const auto = w.automatic_ind
  const gearbox = (auto === 1 || auto === '1') ? 'אוטומטית' : (auto === 0 || auto === '0') ? 'ידנית' : null

  let t = `🚗 דוח רכב — ${plate}\n`
  t += `━━━━━━━━━━━━━━━━━━━━━\n`
  t += `🏭 ${make} ${model} (${year})\n`
  if (color) t += `🎨 צבע: ${color}\n`
  t += `🔑 ק"מ: ${kmStr}\n`
  t += `🔧 טסט: ${testStr}\n`
  t += `👥 בעלויות: ${ownership.length} | נוכחית: ${baalut}\n`
  if (flags.length) { t += '\n'; flags.forEach(f => { t += `${f}\n` }) }

  if (record._same_model_count != null)
    t += `🇮🇱 ${Number(record._same_model_count).toLocaleString('he-IL')} מספר הרכבים לדגם זה על כבישי ישראל\n`

  t += `\n📋 פרטים כלליים\n${'─'.repeat(20)}\n`
  t += row('יצרן', make)
  t += row('דגם', model)
  t += row('רמת גימור', w.ramat_gimur)
  t += row('שנת ייצור', year)
  t += row('צבע', color)
  t += row('בעלות', baalut)
  t += row('ארץ ייצור', w.tozeret_eretz_nm)
  t += row('יבואן', w.tozar)
  t += row('סוג מרכב', w.merkav)
  t += row('מסגרת', record.misgeret)
  t += row('דגם מנוע', record.degem_manoa)
  t += row('מקוריות', record.mkoriut_nm)

  t += `\n⚙️ מפרט טכני\n${'─'.repeat(20)}\n`
  t += row('דלק', record.sug_delek_nm)
  t += row('הנעה', w.hanaa_nm)
  t += row('נפח מנוע', w.nefah_manoa || record.nefach_manoa ? `${w.nefah_manoa || record.nefach_manoa} סמ"ק` : null)
  t += row('כוח סוס', w.koah_sus)
  t += row('הילוכים', gearbox)
  t += row('מושבים', w.mispar_moshavim)
  t += row('דלתות', w.mispar_dlatot)
  t += row('משקל', w.mishkal_kolel ? `${w.mishkal_kolel} ק"ג` : null)
  t += row('גרירה עם בלמים', w.kosher_grira_im_blamim ? `${w.kosher_grira_im_blamim} ק"ג` : null)
  t += row('גרירה ללא בלמים', w.kosher_grira_bli_blamim ? `${w.kosher_grira_bli_blamim} ק"ג` : null)

  t += `\n🔧 גלגלים וצמיגים\n${'─'.repeat(20)}\n`
  t += row('צמיג קדמי', record.zmig_kidmi)
  t += row('צמיג אחורי', record.zmig_ahori || record.zmig_achori)

  t += `\n🛋️ ציוד\n${'─'.repeat(20)}\n`
  t += row('מיזוג', yn(w.mazgan_ind))
  t += row('הגה כוח', yn(w.hege_koah_ind))
  t += row('חלונות חשמל', w.mispar_halonot_hashmal ? `${w.mispar_halonot_hashmal} חלונות` : null)
  t += row('גג שמש', yn(w.halon_bagg_ind))

  t += `\n🛡️ בטיחות ופליטות\n${'─'.repeat(20)}\n`
  t += row('ניקוד בטיחות', w.nikud_betihut)
  t += row('כריות אוויר', w.mispar_kariot_avir ? `${w.mispar_kariot_avir} כריות` : null)
  t += row('ABS', yn(w.abs_ind))
  t += row('ESP', yn(w.bakarat_yatzivut_ind))
  t += row('CO₂ WLTP', w.CO2_WLTP || w.kamut_CO2 ? `${w.CO2_WLTP || w.kamut_CO2} גר'/ק"מ` : null)
  t += row('קבוצת זיהום', record.kvutzat_zihum || record.kvuzat_zihum)

  t += `\n🤖 ADAS\n${'─'.repeat(20)}\n`
  const adasFields = [
    ['שמירת נתיב', yn(w.bakarat_stiya_menativ_ind)],
    ['ניטור קדמי', yn(w.nitur_merhak_milfanim_ind)],
    ['שטח עיוור', yn(w.zihuy_beshetah_nistar_ind)],
    ['בקרת שיוט', yn(w.bakarat_shyut_adaptivit_ind)],
    ['זיהוי הולכי רגל', yn(w.zihuy_holchey_regel_ind)],
    ['בלימת חירום', yn(w.maarechet_ezer_labalam_ind)],
    ['מצלמת רוורס', yn(w.matzlemat_reverse_ind)],
    ['חיישני צמיגים', yn(w.hayshaney_lahatz_avir_batzmigim_ind)],
    ['זיהוי תמרורים', yn(w.zihuy_tamrurey_tnua_ind)],
  ]
  adasFields.forEach(([label, val]) => { t += row(label, val) })

  t += `\n📅 היסטוריה\n${'─'.repeat(20)}\n`
  t += row('רישום ראשון', fmtDate(record.rishum_rishon_dt))
  t += row('עלייה לכביש', fmtDate(record.moed_aliya_lakvish))
  t += row('ק"מ בטסט', km ? `${Number(km).toLocaleString('he-IL')} ק"מ` : null)
  t += row('טסט אחרון', fmtDate(record.mivchan_acharon_dt))
  t += row('תוקף טסט', testStr)
  t += row('שינוי מבנה', yn(record.shinui_mivne_ind))
  t += row('שינוי צבע', yn(record.shnui_zeva_ind))
  t += row('GAPAM', yn(record.gapam_ind))
  t += row('תו נכה', record._tag_nache ? '✅ כן' : '❌ לא')

  t += `\n👥 בעלויות (${ownership.length})\n${'─'.repeat(20)}\n`
  ownership.forEach((o, i) => {
    const emoji = o.baalut === 'פרטי' ? '👤' : o.baalut === 'סוחר' ? '🏢' : '❓'
    t += `${i + 1}. ${emoji} ${o.baalut} — ${fmtBaalutDt(o.baalut_dt)}\n`
  })

  if (recalls.length > 0) {
    t += `\n🔔 ריקולים (${recalls.length})\n${'─'.repeat(20)}\n`
    recalls.forEach(r => {
      if (recallsByPlate) {
        t += `• ${String(r.TAARICH_PTICHA || '').substring(0, 10)} ${r.TEUR_TAKALA || ''}\n`
      } else {
        t += `• ${r.SHNAT_RECALL || ''}: ${r.TEUR_TAKALA || ''}\n`
      }
    })
  } else {
    t += `\n🔔 ריקולים: לא נמצאו\n`
  }

  t += `\n━━━━━━━━━━━━━━━━━━━━━\n`
  t += `מופק על ידי @israelcarinfobot`
  return t
}

// ── sub-components ────────────────────────────────────────────────────────────

// ── SummaryTab ────────────────────────────────────────────────────────────────

function SummaryTab({ record, ownership, recalls, make, model, year, color, km, testStr,
  score, w,
  order, extra }) {

  const kmNum = km ? Number(km) : null
  const age = year ? new Date().getFullYear() - parseInt(year) : null

  const ownersPrivate = ownership.filter(o => o.baalut === 'פרטי').length
  const ownersDealer  = ownership.filter(o => o.baalut === 'סוחר').length

  const sections = {
    ...extra,

    // ── Score card ──
    score: (
      <div style={{
        borderRadius: 20, marginBottom: 14, overflow: 'hidden',
        background: 'var(--bg2)',
        boxShadow: `0 0 0 2px ${score.color}55, 0 6px 22px rgba(20,60,120,0.1)`,
      }}>
        <div style={{
          background: `linear-gradient(135deg, ${score.color}33, ${score.color}11)`,
          padding: '24px 20px', display: 'flex', alignItems: 'center', gap: 20,
        }}>
          {/* Grade circle */}
          <div style={{
            width: 72, height: 72, borderRadius: '50%', flexShrink: 0,
            background: score.bg, border: `3px solid ${score.color}`,
            display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
          }}>
            <span style={{ fontSize: 30, fontWeight: 900, color: score.color, lineHeight: 1 }}>{score.grade}</span>
          </div>
          <div>
            <div style={{ fontSize: 20, fontWeight: 800, color: score.color }}>{score.label}</div>
            <div style={{ fontSize: 13, color: 'var(--hint)', marginTop: 3 }}>
              {make} {model} · {year}
            </div>
            {color && <div style={{ fontSize: 12, color: 'var(--hint)', marginTop: 1 }}>{color}</div>}
          </div>
        </div>

        {/* Score breakdown */}
        <div style={{ padding: '12px 20px 16px', borderTop: '1px solid rgba(0,100,200,0.12)' }}>
          <div style={{ fontSize: 11, color: 'var(--hint)', marginBottom: 8, fontWeight: 600, letterSpacing: 0.5 }}>
            מה מרכיב את הציון
          </div>
          {score.factors.map((f, i) => (
            <div key={i} style={{
              display: 'flex', alignItems: 'center', gap: 8,
              fontSize: 13, paddingBottom: 5,
            }}>
              <span style={{ fontSize: 14, flexShrink: 0 }}>{f.icon}</span>
              <span style={{ color: f.ok ? 'var(--hint)' : f.warn ? '#975a16' : '#c53030' }}>{f.text}</span>
            </div>
          ))}
        </div>

        {/* Quick 4 stats */}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr 1fr', gap: 8, padding: '4px 16px 16px' }}>
          {[
            { icon: '👥', val: ownership.length, label: 'בעלויות' },
            { icon: '🛣️', val: kmNum ? `${Math.round(kmNum / 1000)}K` : '—', label: 'ק"מ' },
            { icon: '📅', val: year || '—', label: 'שנה' },
            { icon: '🔔', val: recalls.length || '✓', label: 'ריקולים' },
          ].map(({ icon, val, label }) => (
            <div key={label} style={{
              background: '#fff', border: '1px solid var(--border)', borderRadius: 12,
              padding: '10px 4px', textAlign: 'center',
            }}>
              <div style={{ fontSize: 16 }}>{icon}</div>
              <div style={{ fontSize: 16, fontWeight: 800, color: 'var(--text)', lineHeight: 1.2, marginTop: 2 }}>{val}</div>
              <div style={{ fontSize: 10, color: 'var(--hint)', marginTop: 2 }}>{label}</div>
            </div>
          ))}
        </div>
      </div>
    ),

    // ── Test status card ──
    test: testStr && (
        <div style={{
          borderRadius: 14, padding: '14px 16px', marginBottom: 14,
          background: 'var(--bg2)', display: 'flex', alignItems: 'center', gap: 12,
        }}>
          <span style={{ fontSize: 28 }}>🔧</span>
          <div>
            <div style={{ fontSize: 12, color: 'var(--hint)', marginBottom: 2 }}>תוקף טסט</div>
            <div style={{ fontWeight: 700, fontSize: 15 }}>{testStr}</div>
          </div>
        </div>
    ),

    // ── Ownership timeline ──
    ownership: ownership.length > 0 && (
        <div style={{
          borderRadius: 14, padding: '14px 16px', marginBottom: 14,
          background: 'var(--bg2)',
        }}>
          <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 12 }}>
            👥 היסטוריית בעלויות
          </div>
          <div style={{ display: 'flex', gap: 8, marginBottom: 12 }}>
            {[
              { label: 'סה"כ', val: ownership.length, color: '#0066d6' },
              { label: 'פרטי', val: ownersPrivate, color: '#177a33' },
              { label: 'סוחר', val: ownersDealer, color: '#975a16' },
            ].map(({ label, val, color }) => (
              <div key={label} style={{
                flex: 1, textAlign: 'center', background: 'var(--bg)',
                borderRadius: 10, padding: '8px 4px',
              }}>
                <div style={{ fontSize: 20, fontWeight: 800, color }}>{val}</div>
                <div style={{ fontSize: 11, color: 'var(--hint)' }}>{label}</div>
              </div>
            ))}
          </div>
          {/* Timeline */}
          <div style={{ position: 'relative', paddingRight: 20 }}>
            <div style={{
              position: 'absolute', right: 7, top: 6, bottom: 6,
              width: 2, background: 'rgba(0,100,200,0.15)', borderRadius: 2,
            }} />
            {ownership.map((o, i) => {
              const isDealer = o.baalut === 'סוחר'
              const dotColor = isDealer ? '#975a16' : '#177a33'
              return (
                <div key={i} style={{
                  display: 'flex', alignItems: 'center', gap: 12,
                  paddingBottom: i < ownership.length - 1 ? 10 : 0,
                }}>
                  <div style={{
                    width: 14, height: 14, borderRadius: '50%', flexShrink: 0,
                    background: dotColor, border: '2px solid var(--bg2)',
                    position: 'relative', zIndex: 1,
                  }} />
                  <div style={{ flex: 1, display: 'flex', justifyContent: 'space-between', fontSize: 13 }}>
                    <span style={{ color: 'var(--text)', fontWeight: 500 }}>
                      {isDealer ? '🏢' : '👤'} {o.baalut || '?'}
                    </span>
                    <span style={{ color: 'var(--hint)' }}>{fmtBaalutDt(o.baalut_dt)}</span>
                  </div>
                </div>
              )
            })}
          </div>
        </div>
    ),

    // ── Key specs ──
    main_details: (
      <div style={{
        borderRadius: 14, padding: '14px 16px', marginBottom: 14,
        background: 'var(--bg2)',
      }}>
        <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 10 }}>⚙️ פרטים עיקריים</div>
        {[
          ['סוג דלק',     record.sug_delek_nm],
          ['תיבת הילוכים', w.automatic_ind != null ? ((w.automatic_ind === 1 || w.automatic_ind === '1') ? 'אוטומטית' : 'ידנית') : null],
          ['כוח סוס',     w.koah_sus ? `${w.koah_sus} כ"ס` : null],
          ['מושבים',      w.mispar_moshavim],
          ['ניקוד בטיחות', w.nikud_betihut],
          ['בעלות נוכחית', record.baalut],
          ['יבואן',       w.tozar],
        ].filter(([, val]) => val != null && val !== '').map(([label, val]) => (
          <div key={label} style={{
            display: 'flex', justifyContent: 'space-between', alignItems: 'center',
            padding: '6px 0', borderBottom: '1px solid rgba(0,100,200,0.1)', fontSize: 13,
          }}>
            <span style={{ color: 'var(--hint)' }}>{label}</span>
            <span style={{ fontWeight: 600 }}>{val}</span>
          </div>
        ))}
      </div>
    ),

    // ── Recalls summary ──
    recalls: (
      <div style={{
        borderRadius: 14, padding: '14px 16px', marginBottom: 14,
        background: recalls.length > 0 ? '#c5303011' : '#177a3314',
        border: `1px solid ${recalls.length > 0 ? '#c5303033' : '#177a3333'}`,
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <span style={{ fontSize: 22 }}>{recalls.length > 0 ? '⚠️' : '✅'}</span>
          <div>
            <div style={{ fontWeight: 700, fontSize: 14 }}>
              {recalls.length > 0 ? `${recalls.length} ריקולים ידועים` : 'אין ריקולים ידועים'}
            </div>
            {recalls.length > 0 && (
              <div style={{ fontSize: 12, color: 'var(--hint)', marginTop: 2 }}>
                {recalls[0].TEUR_TAKALA || recalls[0].SHNAT_RECALL || ''}
              </div>
            )}
          </div>
        </div>
      </div>
    ),
  }

  return <div>{order.map(id => <Fragment key={id}>{sections[id]}</Fragment>)}</div>
}

// ── Row & Sec ─────────────────────────────────────────────────────────────────

function Row({ label, value }) {
  if (value === null || value === undefined || value === '') return null
  return (
    <div className="info-row">
      <span className="info-label">{label}</span>
      <span className="info-value" style={{ textAlign: 'end' }}>{String(value)}</span>
    </div>
  )
}

function Sec({ title, children }) {
  const kids = Array.isArray(children) ? children.flat() : [children]
  if (!kids.some(c => c !== null && c !== undefined && c !== false)) return null
  return (
    <div className="card" style={{ padding: '24px 20px' }}>
      <div className="card-title" style={{ marginBottom: 16 }}>{title}</div>
      {children}
    </div>
  )
}

// ── main component ────────────────────────────────────────────────────────────

// Shared header of the premium cards: title on ONE line with the "subscribers only" badge beside it;
// the optional public-mode explanation sits on its own line underneath (never squeezes the title).
export default function ReportPage({ plate, onBack, user, onNavigate }) {
  const [activeTab, setActiveTab] = useState('summary')
  const layout = useReportLayout()
  const [record, setRecord] = useState(null)
  const [error, setError] = useState(null)
  const [retryToken, setRetryToken] = useState(0)
  const [copied, setCopied] = useState(false)
  const [marketData, setMarketData] = useState(undefined) // undefined=loading, null=disabled/error
  const [saleAd, setSaleAd] = useState(null)
  const [adCopied, setAdCopied] = useState(false)
  const [pdfLoading, setPdfLoading] = useState(false)
  const [pdfSent, setPdfSent] = useState(false)
  const [note, setNote] = useState('')
  const [noteSaved, setNoteSaved] = useState(false)
  const [noteDirty, setNoteDirty] = useState(false)
  const [noteSaving, setNoteSaving] = useState(false)
  const [watchState, setWatchState] = useState('idle') // idle | confirm | loading | done | error | exists
  const [plateWatchState, setPlateWatchState] = useState('idle') // idle | loading | done | error | exists
  const [garageEntry, setGarageEntry] = useState(undefined) // undefined=loading, null=none, obj=owned
  const [buying, setBuying] = useState(false)
  const [buyPrice, setBuyPrice] = useState('')
  const [buyKm, setBuyKm] = useState('')
  const [buyNotes, setBuyNotes] = useState('')
  const [buySubmitting, setBuySubmitting] = useState(false)

  useEffect(() => {
    if (!plate) { setError('NO_PLATE'); return }
    setError(null)
    let cancelled = false
    let revealTimer = null
    // Never make the user wait just to show the loader: a short minimum only avoids a flash when the
    // answer is instant (cache hit); real lookups show the report as soon as the data arrives.
    const MIN_LOADING_MS = 500
    const startedAt = Date.now()
    const revealRecord = (r) => {
      const remaining = MIN_LOADING_MS - (Date.now() - startedAt)
      if (remaining > 0) {
        revealTimer = setTimeout(() => { if (!cancelled) setRecord(r) }, remaining)
      } else {
        setRecord(r)
      }
    }
    fetchVehicle(plate)
      .then(r => {
        revealRecord(r)
        const realPlate = String(r.mispar_rechev || plate)   // VIN search resolves to the plate
        checkGarage(realPlate).then(setGarageEntry).catch(() => setGarageEntry(null))
        if (user?.show_watch) {
          fetchPlateWatches().then(list => {
            if (list.some(w => String(w.plate) === realPlate && w.active)) setPlateWatchState('exists')
          }).catch(() => {})
        }
        const mk = String(r.tozeret_nm || '').trim()
        const mdl = String(r.kinuy_mishari || r.degem_nm || '').trim()
        const yr = r.shnat_yitzur ? String(r.shnat_yitzur) : ''
        if (mk && user?.show_watch) {
          fetchUserWatches().then(watches => {
            const exists = watches.some(w =>
              w.make === mk && w.model === mdl &&
              String(w.year ?? '') === yr
            )
            if (exists) setWatchState('exists')
          }).catch(() => {})
        }
        return fetchMarketPrice(String(r.mispar_rechev || plate))
          .then(d => setMarketData(d))
          .catch(() => setMarketData(null))
      })
      .catch(e => {
        if (cancelled) return
        const known = ['QUOTA_EXCEEDED', 'CONSENT_REQUIRED', 'NOT_FOUND', 'NETWORK_ERROR', 'SERVER_ERROR', 'MAINTENANCE']
        setError(known.includes(e.message) ? e.message : 'SERVER_ERROR')
      })
    fetchNote(plate).then(n => { if (!cancelled) { setNote(n || ''); setNoteDirty(false) } }).catch(() => {})
    return () => { cancelled = true; if (revealTimer) clearTimeout(revealTimer) }
  }, [plate, retryToken])

  if (error) {
    const ERROR_INFO = {
      NO_PLATE:       { icon: '❓', text: 'לא צוין מספר רכב', retry: false },
      QUOTA_EXCEEDED: { icon: '🔒', text: 'לא ניתן לבצע חיפוש כרגע', retry: false },
      CONSENT_REQUIRED: { icon: '👋', text: 'כדי לחפש יש לאשר את תנאי השימוש. סגור ופתח מחדש את המיני-אפ, או שלח /start לבוט', retry: true },
      NOT_FOUND:      { icon: '🔍', text: 'לא נמצא רכב עם מספר הרישוי הזה. ודא שהמספר הוקלד נכון', retry: false },
      NETWORK_ERROR:  { icon: '📡', text: 'בעיית חיבור לאינטרנט. בדוק את החיבור ונסה שוב', retry: true },
      MAINTENANCE:    { icon: '🔧', text: 'השירות בתחזוקה כרגע — נחזור בקרוב', retry: true },
      SERVER_ERROR:   { icon: '⚠️', text: 'אירעה שגיאה בטעינת הנתונים. נסה שוב בעוד רגע', retry: true },
    }
    const info = ERROR_INFO[error] || ERROR_INFO.SERVER_ERROR
    return (
      <div className="page">
        <div className="card" role="alert" style={{
          display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10,
          padding: '40px 20px', textAlign: 'center', marginTop: 24,
        }}>
          <span style={{ fontSize: 40 }} aria-hidden="true">{info.icon}</span>
          <h1 style={{ fontSize: 16, fontWeight: 700 }}>{info.text}</h1>
        </div>
        <div style={{ display: 'flex', gap: 8, marginTop: 16 }}>

          {info.retry && (
            <button className="btn" style={{ flex: 1, marginTop: 0 }}
              onClick={() => setRetryToken(t => t + 1)}>🔄 נסה שוב</button>
          )}
          <button className="btn btn-outline" style={{ flex: 1, marginTop: 0 }}
            onClick={() => onBack ? onBack('home') : window.Telegram?.WebApp?.close()}>חזור</button>
        </div>
      </div>
    )
  }
  if (!record) return (
    <div className="page">
      {onBack && <BackButton onClick={onBack} />}
      <VehicleLookupLoader plate={plate} />
    </div>
  )

  const w = record._wltp || {}
  const ownership = record._ownership || []
  const recalls = record._recalls || []
  const recallsByPlate = record._recalls_by_plate

  const plateNum = record.mispar_rechev || plate
  const make = record.tozeret_nm || ''
  const model = record.kinuy_mishari || record.degem_nm || ''
  const year = String(record.shnat_yitzur || '')
  const color = record.tzeva_rechev || ''
  const km = record.kilometer_test_aharon
  const testStr = testStatus(record.tokef_dt)

  // overall status
  const scrapped = record._scrapped_dt
  const inactive = record._inactive_registry || record._was_rental
  const inactiveNd = record._inactive_no_degem
  const bodyChange = String(record.shinui_mivne_ind || '').trim() === '1'
  const flags = []
  if (scrapped) flags.push('🚨 רכב גרוטאה — אינו רשאי לנסוע על הכביש')
  if (inactiveNd) flags.push('⚠️ רישום לא פעיל ללא קוד דגם')
  else if (inactive) flags.push('⚠️ רשום במאגר רכב לא פעיל')
  if (bodyChange) flags.push('⚠️ שינוי מבנה רשום')
  if (record._personal_import) flags.push('📦 רכב יבוא אישי')

  let statusLabel = '🟢 תקין'
  let statusColor = '#14702d'
  if (scrapped || inactive || inactiveNd) { statusLabel = '🔴 דורש בדיקה'; statusColor = '#c53030' }
  else if (bodyChange || (testStr && (testStr.startsWith('🟡') || testStr.startsWith('🔴')))) {
    statusLabel = '🟡 שים לב'; statusColor = '#975a16'
  }

  const auto = w.automatic_ind
  const gearbox = (auto === 1 || auto === '1') ? 'אוטומטית' : (auto === 0 || auto === '0') ? 'ידנית' : null

  const engineCc = w.nefah_manoa || record.nefach_manoa
  const weight = w.mishkal_kolel
  const height = w.gova
  const towWith = w.kosher_grira_im_blamim
  const towWithout = w.kosher_grira_bli_blamim

  async function handleConfirmBuy() {
    const price = parseFloat(buyPrice)
    if (!price || price <= 0) return
    setBuySubmitting(true)
    try {
      await addToGarage({
        plate: plateNum,
        purchase_price: price,
        purchase_km: buyKm ? parseInt(buyKm, 10) : null,
        notes: buyNotes,
        vehicle_data: record,
      })
      const entry = await checkGarage(plateNum)
      setGarageEntry(entry)
      setBuying(false)
    } catch (err) {
      const msg = err?.message === 'already_owned'
        ? 'הרכב הזה כבר קיים ב"רכבים שקניתי" שלך.'
        : `שגיאה בשמירה${err?.message ? ` (${err.message})` : ''}. נסה שוב.`
      window.Telegram?.WebApp?.showAlert(msg)
    } finally {
      setBuySubmitting(false)
    }
  }

  async function handleCopy() {
    const text = buildFullText(record, ownership)
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      setTimeout(() => setCopied(false), 2200)
    } catch { /* ignore */ }
  }

  // ── score calculation ────────────────────────────────────────────────────
  function calcScore() {
    let score = 100
    const factors = []
    const age = year ? new Date().getFullYear() - parseInt(year) : 0
    const kmNum = km ? Number(km) : 0
    const expectedKm = age * 15000

    if (scrapped || inactive || inactiveNd) {
      score -= 50
      factors.push({ icon: '🚨', text: scrapped ? 'רכב גרוטאה' : 'רישום לא פעיל', ok: false })
    }
    if (bodyChange) {
      score -= 20
      factors.push({ icon: '⚠️', text: 'שינוי מבנה רשום', warn: true })
    }

    const owners = ownership.length
    if (owners >= 5) { score -= 20; factors.push({ icon: '👥', text: `${owners} בעלויות — גבוה`, ok: false }) }
    else if (owners >= 3) { score -= 10; factors.push({ icon: '👥', text: `${owners} בעלויות`, warn: true }) }
    else if (owners === 2) { score -= 5; factors.push({ icon: '👥', text: '2 בעלויות', warn: true }) }
    else { factors.push({ icon: '👥', text: 'בעלות יחידה', ok: true }) }

    if (kmNum && expectedKm) {
      if (kmNum > expectedKm * 1.4) {
        score -= 15
        factors.push({ icon: '🛣️', text: `ק"מ גבוה ביחס לגיל (${Math.round(kmNum / 1000)}K)`, ok: false })
      } else {
        factors.push({ icon: '🛣️', text: `ק"מ סביר לגיל (${Math.round(kmNum / 1000)}K)`, ok: true })
      }
    }

    if (testStr) {
      if (testStr.startsWith('🔴')) { score -= 15; factors.push({ icon: '🔧', text: 'טסט פג תוקף', ok: false }) }
      else if (testStr.startsWith('🟡')) { score -= 5; factors.push({ icon: '🔧', text: 'טסט פג בקרוב', warn: true }) }
      else { factors.push({ icon: '🔧', text: 'טסט בתוקף', ok: true }) }
    }

    if (recalls.length >= 3) {
      score -= 10
      factors.push({ icon: '🔔', text: `${recalls.length} ריקולים ידועים`, ok: false })
    } else if (recalls.length >= 1) {
      score -= 5
      factors.push({ icon: '🔔', text: `${recalls.length} ריקול ידוע`, warn: true })
    } else {
      factors.push({ icon: '🔔', text: 'אין ריקולים ידועים', ok: true })
    }

    if (record._personal_import) factors.push({ icon: '📦', text: 'יבוא אישי', warn: true })

    score = Math.max(0, Math.min(100, score))
    const base = { factors }
    if (score >= 80) return { ...base, grade: 'A', label: 'מצוין', color: '#177a33', bg: '#177a331f' }
    if (score >= 60) return { ...base, grade: 'B', label: 'טוב', color: '#975a16', bg: '#975a1622' }
    if (score >= 40) return { ...base, grade: 'C', label: 'בינוני', color: '#964a08', bg: '#964a0822' }
    return { ...base, grade: 'D', label: 'דורש בדיקה', color: '#c53030', bg: '#c5303022' }
  }
  const score = calcScore()

  const costsCard = (() => {
    const c = record._costs
    if (!c) return null
    const rows = []
    if (c.licence) rows.push(['📋 אגרת רישוי שנתית', `₪${c.licence.total.toLocaleString()} (קבוצה ${c.licence.group}, כולל תוספת שידור)`])
    if (c.test_fee) rows.push(['🔧 אגרת טסט', `~₪${c.test_fee}`])
    if (c.energy) {
      rows.push(['⛽ עלות נסיעה', c.energy.kind === 'kwh'
        ? `~${c.energy.cost_per_km.toFixed(2)} ₪/ק״מ בטעינה ביתית (~${c.energy.fast_cost_per_km.toFixed(2)} ₪ בעמדה מהירה)`
        : `~${c.energy.cost_per_km.toFixed(2)} ₪/ק״מ (${c.energy.per_100km} ליטר/100 ק״מ)`])
      rows.push(['🛣 אנרגיה בשנה', `~₪${c.energy.annual.toLocaleString()} לפי ${c.annual_km.toLocaleString()} ק״מ`])
    }
    if (c.annual_total) rows.push(['🧾 סך אחזקה משוער', `~₪${c.annual_total.toLocaleString()} בשנה (~₪${c.monthly_total.toLocaleString()}/חודש)`])
    if (!rows.length) return null
    return (
      <div className="card" style={{ marginBottom: 12 }}>
        <div style={{ fontSize: 15, fontWeight: 700, marginBottom: 10 }}>🧾 עלויות אחזקה</div>
        {rows.map(([label, value]) => (
          <div key={label} style={{ display: 'flex', justifyContent: 'space-between', gap: 12, padding: '6px 0', fontSize: 14 }}>
            <span style={{ color: 'var(--hint)' }}>{label}</span>
            <b style={{ textAlign: 'left' }}>{value}</b>
          </div>
        ))}
        <div style={{ fontSize: 12, color: 'var(--hint)', marginTop: 8, lineHeight: 1.6 }}>
          הערכה בלבד, בלי ביטוח וטיפולים. האגרה לפי הטבלה הרשמית מאפריל 2026; הסכום המדויק ברשיון הרכב.
        </div>
        <button
          type="button"
          className="btn btn-secondary"
          style={{ marginTop: 12, width: '100%', fontSize: 14 }}
          onClick={async () => {
            try {
              const res = await fetchSaleAd(plateNum)
              setSaleAd(res.ad)
              setAdCopied(false)
            } catch { window.Telegram?.WebApp?.showAlert('לא הצלחתי להכין מודעה כרגע, נסה שוב') }
          }}
        >
          📝 הכן לי מודעת מכירה
        </button>
        {saleAd && (
          <>
            <pre style={{
              whiteSpace: 'pre-wrap', direction: 'rtl', textAlign: 'right', fontFamily: 'inherit',
              fontSize: 14, lineHeight: 1.6, background: 'var(--bg)', borderRadius: 10,
              padding: '12px', marginTop: 12,
            }}>{saleAd}</pre>
            <button
              type="button"
              className="btn"
              style={{ marginTop: 10, width: '100%', fontSize: 14 }}
              onClick={async () => {
                try { await navigator.clipboard.writeText(saleAd); setAdCopied(true) }
                catch { window.Telegram?.WebApp?.showAlert('ההעתקה לא עבדה, אפשר לסמן ולהעתיק ידנית') }
              }}
            >
              {adCopied ? '✅ הועתק!' : '📋 העתק את המודעה'}
            </button>
          </>
        )}
      </div>
    )
  })()

  const marketCard = (() => {
    // Locked: server says unauthorized, or the user is not entitled (no data returned).
    const locked = marketData?.authorized === false || (!marketData && user?.show_market_price === false)
    const authorized = !locked
    // Never put real numbers in the DOM for a locked user: use placeholders.
    const stats = locked
      ? { median: 85000, min: 68000, max: 104000, avgKm: 92000 }
      : getMarketStats(marketData, marketData?.year)
    if (!stats) return null
    const { median, min, max, avgKm } = stats
    return (
      <PremiumLock locked={locked} title="מחיר שוק – Yad2" publicLabel={marketData?.public_label} onNavigate={onNavigate}>
      <div className="card" style={locked ? { margin: 0 } : { marginBottom: 12 }} {...(locked ? {} : { 'aria-label': 'מחיר שוק', role: 'group' })}>
        {/* Header */}
        <PremiumHeader title="💰 מחיר שוק – Yad2" publicLabel={!locked ? marketData?.public_label : ''} />
        {/* Stats — only values blurred for unauthorized users */}
        {[
          ['ממוצע שוק',  `₪${median.toLocaleString()}`],
          ['מינימום',    `₪${min.toLocaleString()}`],
          ['מקסימום',    `₪${max.toLocaleString()}`],
          ...(avgKm ? [['ק״מ ממוצע', `${avgKm.toLocaleString()} ק״מ`]] : []),
        ].map(([label, val]) => (
          <div key={label} style={{
            display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start',
            padding: '6px 0', borderBottom: '1px solid rgba(0,100,200,0.1)', fontSize: 14, gap: 8,
          }}>
            <span style={{ color: 'var(--hint)', flexShrink: 0, minWidth: 120 }}>{label}</span>
            <span dir="ltr" style={{ fontWeight: 500, textAlign: 'end' }}>{val}</span>
          </div>
        ))}
        {authorized && marketData?.trend?.points?.length >= 2 && (() => {
          const pts = marketData.trend.points
          const vals = pts.map(p => p.median)
          const minV = Math.min(...vals), maxV = Math.max(...vals)
          const range = (maxV - minV) || 1
          const coords = pts.map((p, i) =>
            `${(i / (pts.length - 1)) * 100},${26 - ((p.median - minV) / range) * 22}`).join(' ')
          const ch = marketData.trend.change_90d || marketData.trend.change_30d
          return (
            <div style={{ marginTop: 10, paddingTop: 8, borderTop: '1px solid rgba(0,100,200,0.1)' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 13, marginBottom: 4 }}>
                <span style={{ color: 'var(--hint)' }}>📈 מגמת מחיר ({marketData.trend.span_days} ימים)</span>
                {ch && <span style={{ fontWeight: 700, color: ch.pct > 0 ? '#177a33' : ch.pct < 0 ? '#c53030' : 'var(--hint)' }}>
                  {ch.pct > 0 ? '▲' : ch.pct < 0 ? '▼' : ''} {Math.abs(ch.pct)}% ב־{ch.days} ימים
                </span>}
              </div>
              <svg viewBox="0 0 100 30" preserveAspectRatio="none" style={{ width: '100%', height: 36, display: 'block' }} aria-hidden="true">
                <polyline points={coords} fill="none" stroke="#0066d6" strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
              </svg>
            </div>
          )
        })()}
        {/* Yad2 button — active for authorized, disabled for others */}
        {authorized && marketData?.yad2_url ? (
          <a href={marketData.yad2_url} target="_blank" rel="noopener noreferrer" style={{
            display: 'block', marginTop: 10, padding: '8px 0',
            background: '#c23400', color: '#fff',
            borderRadius: 10, textAlign: 'center', fontSize: 13,
            fontWeight: 700, textDecoration: 'none',
          }}>חפש ב-Yad2</a>
        ) : (
          <div aria-disabled="true" style={{
            display: 'block', marginTop: 10, padding: '8px 0',
            background: 'rgba(0,0,0,0.12)', color: 'var(--hint)',
            borderRadius: 10, textAlign: 'center', fontSize: 13,
            fontWeight: 700, cursor: 'not-allowed',
          }}>חפש ב-Yad2</div>
        )}
        {/* Facebook Marketplace button — always active, search in English */}
        {(() => {
          const makeEn  = MAKE_EN[make]  || make
          const modelEn = MODEL_EN[model] || model
          const query = [makeEn, modelEn, year].filter(Boolean).join(' ')
          if (!query) return null
          const fbUrl = `https://www.facebook.com/marketplace/search/?query=${encodeURIComponent(query)}&category_id=vehicles`
          return (
            <a href={fbUrl} target="_blank" rel="noopener noreferrer" style={{
              display: 'block', marginTop: 8, padding: '8px 0',
              background: '#1663c7', color: '#fff',
              borderRadius: 10, textAlign: 'center', fontSize: 13,
              fontWeight: 700, textDecoration: 'none',
            }}>חפש ב-Facebook Marketplace</a>
          )
        })()}
      </div>
      </PremiumLock>
    )
  })()

  const watchLocked = !user?.show_watch
  const watchCard = (watchLocked || make) && (
    <PremiumLock locked={watchLocked} title="התראות יד2" publicLabel={user?.watch_public_label} onNavigate={onNavigate}>
    <div className="card" style={watchLocked ? { margin: 0 } : { marginBottom: 12 }}>
      <PremiumHeader title="🔔 התראות יד2" publicLabel={!watchLocked ? user?.watch_public_label : ''} />
      <div style={{ fontSize: 13, color: 'var(--hint)', marginBottom: 12 }}>
        קבל התראה בטלגרם כשתתווסף מודעה חדשה ל-Yad2 עבור <strong>{(watchLocked ? 'יונדאי i20 2019' : [make, model, year].filter(Boolean).join(' '))}</strong>
      </div>
      {(watchState === 'exists') ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ textAlign: 'center', color: '#0066d6', fontWeight: 700, fontSize: 14, padding: '4px 0' }}>
            🔔 מעקב פעיל לרכב זה
          </div>
          <button
            onClick={() => onBack('watches')}
            style={{
              display: 'block', width: '100%', padding: '9px 0',
              background: '#0066d61f', color: '#0066d6',
              borderRadius: 10, fontSize: 13, fontWeight: 600,
              border: '1px solid #0066d64d', cursor: 'pointer',
            }}
          >📋 עבור לרשימת המעקבים שלי</button>
        </div>
      ) : watchState === 'done' ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div role="status" style={{ textAlign: 'center', color: '#177a33', fontWeight: 700, fontSize: 14, padding: '4px 0' }}>
            ✅ המעקב נוסף בהצלחה!
          </div>
          <button
            onClick={() => onBack('watches')}
            style={{
              display: 'block', width: '100%', padding: '9px 0',
              background: '#0066d61f', color: '#0066d6',
              borderRadius: 10, fontSize: 13, fontWeight: 600,
              border: '1px solid #0066d64d', cursor: 'pointer',
            }}
          >📋 עבור לרשימת המעקבים שלי</button>
        </div>
      ) : watchState === 'error' ? (
        <div role="alert" style={{ textAlign: 'center', color: '#c53030', fontSize: 13, padding: '8px 0' }}>
          ❌ שגיאה בהוספת המעקב. ייתכן שהגעת למגבלת המעקבים.
        </div>
      ) : (
        <button
          onClick={async () => {
            setWatchState('loading')
            try {
              await createUserWatch({ make, model, year: year ? parseInt(year) : null })
              setWatchState('done')
            } catch {
              setWatchState('error')
            }
          }}
          disabled={watchState === 'loading'}
          style={{
            display: 'block', width: '100%', padding: '9px 0',
            background: watchState === 'loading' ? 'rgba(0,0,0,0.12)' : '#0066d6',
            color: watchState === 'loading' ? 'var(--hint)' : '#fff',
            borderRadius: 10, fontSize: 13, fontWeight: 700,
            border: 'none', cursor: watchState === 'loading' ? 'not-allowed' : 'pointer',
          }}
        >
          {watchState === 'loading' ? '⏳ מוסיף מעקב...' : '🔔 הוסף מעקב ביד2'}
        </button>
      )}
      <div style={{ marginTop: 12, paddingTop: 10, borderTop: '1px solid rgba(0,100,200,0.1)' }}>
        <div style={{ fontSize: 13, color: 'var(--hint)', marginBottom: 8 }}>
          👀 מעקב אחרי הרכב הזה — התראה בטלגרם אם ישתנה משהו במרשם (בעלות, טסט, ק״מ, ריקול).
        </div>
        {plateWatchState === 'exists' || plateWatchState === 'done' ? (
          <div role="status" style={{ textAlign: 'center', color: '#177a33', fontWeight: 700, fontSize: 14, padding: '4px 0' }}>
            ✅ עוקב אחרי הרכב הזה
          </div>
        ) : plateWatchState === 'error' ? (
          <div role="alert" style={{ textAlign: 'center', color: '#c53030', fontSize: 13, padding: '4px 0' }}>
            ❌ שגיאה בהוספת המעקב. ייתכן שהגעת למגבלת המעקבים.
          </div>
        ) : plateWatchState === 'confirm' || plateWatchState === 'loading' ? (
          <div>
            <div style={{ fontSize: 13, lineHeight: 1.55, marginBottom: 10 }}>
              פעם ביום נבדוק את הרכב במרשם משרד התחבורה. אם משהו ישתנה — בעלות, טסט,
              ק״מ (כולל ירידה חשודה), צבע, ריקול, סטטוס לא פעיל/גרוטאה, יבוא אישי או תג נכה —
              תקבל הודעה בטלגרם עם מה שהשתנה. אפשר לעקוב אחרי עד 10 רכבים ולהפסיק בכל רגע
              ממסך המעקבים. המעקב הוא חלק מהמנוי (Premium).
              <div style={{ fontWeight: 700, marginTop: 6 }}>להפעיל מעקב אחרי הרכב הזה?</div>
            </div>
            <div style={{ display: 'flex', gap: 8 }}>
              <button
                onClick={async () => {
                  setPlateWatchState('loading')
                  try { await createPlateWatch(plateNum); setPlateWatchState('done') }
                  catch { setPlateWatchState('error') }
                }}
                disabled={plateWatchState === 'loading'}
                style={{
                  flex: 1, padding: '9px 0',
                  background: plateWatchState === 'loading' ? 'rgba(0,0,0,0.12)' : '#0066d6',
                  color: plateWatchState === 'loading' ? 'var(--hint)' : '#fff',
                  borderRadius: 10, fontSize: 13, fontWeight: 700,
                  border: 'none', cursor: plateWatchState === 'loading' ? 'not-allowed' : 'pointer',
                }}
              >{plateWatchState === 'loading' ? '⏳ מוסיף מעקב...' : '✅ אישור מעקב'}</button>
              <button
                onClick={() => setPlateWatchState('idle')}
                disabled={plateWatchState === 'loading'}
                style={{
                  flex: 1, padding: '9px 0', background: 'rgba(0,0,0,0.06)',
                  color: 'var(--text)', borderRadius: 10, fontSize: 13, fontWeight: 700,
                  border: 'none', cursor: plateWatchState === 'loading' ? 'not-allowed' : 'pointer',
                }}
              >❌ ביטול</button>
            </div>
          </div>
        ) : (
          <button
            onClick={() => setPlateWatchState('confirm')}
            style={{
              display: 'block', width: '100%', padding: '9px 0',
              background: '#0066d6', color: '#fff',
              borderRadius: 10, fontSize: 13, fontWeight: 700,
              border: 'none', cursor: 'pointer',
            }}
          >👀 עקוב אחרי הרכב הזה</button>
        )}
      </div>
    </div>
    </PremiumLock>
  )

  // ── PDF send (premium) — notes live in the summary tab ──
  const pdfAuthorized = !!user?.show_pdf_report
  async function handleDownload() {
    setPdfLoading(true)
    try {
      if (note.trim()) await saveNote(plateNum, note)
      await requestPdfReport(plateNum)
      setPdfSent(true)
    } catch {
      window.Telegram?.WebApp?.showAlert('שגיאה ביצירת הדוח. נסה שוב.')
    } finally {
      setPdfLoading(false)
    }
  }
  async function handleNoteSave() {
    setNoteSaving(true)
    try {
      await saveNote(plateNum, note)
      setNoteSaved(true)
      setNoteDirty(false)
      setTimeout(() => setNoteSaved(false), 2000)
    } catch { /* silent */ }
    setNoteSaving(false)
  }
  const pdfCard = (
    <PremiumLock locked={!pdfAuthorized} title="דוח PDF" publicLabel={user?.pdf_public_label} onNavigate={onNavigate}>
    <div className="card" style={!pdfAuthorized ? { margin: 0 } : { marginBottom: 12 }}>
      <PremiumHeader title="📄 דוח PDF" publicLabel={pdfAuthorized ? user?.pdf_public_label : ''} />
      <div style={{ fontSize: 13, color: 'var(--hint)', marginBottom: 8, lineHeight: 1.5 }}>
        דוח PDF מלא כולל הערות אישיות — יישלח לצ'אט שלך לשמירה ולשיתוף.
      </div>
      {pdfAuthorized ? (
        pdfSent ? (
          <div role="status" style={{
            width: '100%', padding: '10px 0', borderRadius: 10,
            background: 'rgba(23,122,51,0.12)', color: '#177a33',
            textAlign: 'center', fontSize: 14, fontWeight: 700,
          }}>✅ הדוח נשלח לצ'אט שלך!</div>
        ) : (
          <button
            onClick={handleDownload}
            disabled={pdfLoading}
            style={{
              width: '100%', padding: '10px 0', minHeight: 44, border: 'none', borderRadius: 10,
              background: pdfLoading ? '#9aa4b2' : 'var(--grad-primary)',
              color: '#fff', fontSize: 14, fontWeight: 700, cursor: pdfLoading ? 'default' : 'pointer',
            }}
          >
            {pdfLoading ? '⏳ מכין דוח...' : '📤 שלח דוח PDF לצ\'אט'}
          </button>
        )
      ) : (
        <div style={{
          width: '100%', padding: '10px 0', borderRadius: 10,
          background: 'var(--grad-primary)', color: '#fff',
          textAlign: 'center', fontSize: 14, fontWeight: 700,
        }}>📤 שלח דוח PDF לצ'אט</div>
      )}
    </div>
    </PremiumLock>
  )

  const modelCountCard = (
    <div className="stat-card" style={{ marginBottom: 14 }}>
      <div style={{ fontSize: 22, fontWeight: 600, color: 'var(--text)' }}>
        {record._same_model_count != null
          ? Number(record._same_model_count).toLocaleString('he-IL')
          : '—'}
      </div>
      <div className="stat-label">🇮🇱 מספר הרכבים לדגם זה על כבישי ישראל</div>
    </div>
  )

  // ── Garage ("רכבים שקניתי") — shown in the summary ──
  const garageCard = garageEntry !== undefined && (
        <div className="card" style={{ marginBottom: 12 }}>
          {garageEntry ? (
            <>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
                <span style={{
                  fontSize: 11, fontWeight: 700, background: '#0066d61f', color: '#0066d6',
                  borderRadius: 20, padding: '4px 10px',
                }}>🚗 במלאי שלי</span>
              </div>
              <div style={{ fontSize: 13, color: 'var(--hint)', marginBottom: 10 }}>
                הרכב הזה כבר נמצא ב"רכבים שקניתי" שלך.
              </div>
              <button className="btn btn-secondary" style={{ width: '100%', border: '1.5px solid var(--border)' }}
                onClick={() => onNavigate('garage')}>📂 עבור לרכבים שקניתי</button>
            </>
          ) : buying ? (
            <>
              <div style={{ fontWeight: 700, fontSize: 15, marginBottom: 10 }}>💰 הוספה ל"רכבים שקניתי"</div>
              <label style={{ display: 'block', marginBottom: 10 }}>
                <span style={{ display: 'block', fontSize: 12, color: 'var(--hint)', marginBottom: 4, fontWeight: 600 }}>מחיר רכישה (₪)</span>
                <input
                  type="number" className="input" style={{ background: 'var(--bg)', border: '1.5px solid var(--border-input)' }}
                  value={buyPrice} onChange={e => setBuyPrice(e.target.value)}
                />
              </label>
              <label style={{ display: 'block', marginBottom: 10 }}>
                <span style={{ display: 'block', fontSize: 12, color: 'var(--hint)', marginBottom: 4, fontWeight: 600 }}>ק"מ בזמן הרכישה</span>
                <input
                  type="number" className="input" style={{ background: 'var(--bg)', border: '1.5px solid var(--border-input)' }}
                  value={buyKm} onChange={e => setBuyKm(e.target.value)}
                />
              </label>
              <label style={{ display: 'block', marginBottom: 10 }}>
                <span style={{ display: 'block', fontSize: 12, color: 'var(--hint)', marginBottom: 4, fontWeight: 600 }}>הערות / הוצאות נוספות (לא חובה)</span>
                <textarea
                  className="input" rows={3}
                  placeholder={'לדוגמה: יש לתקן כנף שמאל, יש להחליף מצבר'}
                  value={buyNotes} onChange={e => setBuyNotes(e.target.value)}
                  style={{ background: 'var(--bg)', border: '1.5px solid var(--border-input)', resize: 'vertical', fontFamily: 'inherit' }}
                />
              </label>
              <div style={{ display: 'flex', gap: 8 }}>
                <button className="btn" style={{ flex: 1 }} disabled={buySubmitting || !buyPrice}
                  onClick={handleConfirmBuy}>{buySubmitting ? '...' : 'שמור'}</button>
                <button className="btn btn-secondary" style={{ flex: 1, border: '1.5px solid var(--border)' }} onClick={() => setBuying(false)}>ביטול</button>
              </div>
            </>
          ) : (
            <button className="btn" style={{ width: '100%' }} onClick={() => setBuying(true)}>
              🚗 קניתי את הרכב הזה
            </button>
          )}
        </div>
  )

  const notesCard = (
      <div className="card" style={{ marginBottom: 12 }}>
        <div style={{ fontWeight: 700, fontSize: 15, marginBottom: 10 }}>📝 הערות אישיות לרכב זה</div>
        {pdfAuthorized ? (
          <>
            <textarea
              aria-label="הערות אישיות לרכב"
              value={note}
              onChange={e => { setNote(e.target.value); setNoteDirty(true) }}
              rows={4}
              style={{
                width: '100%', boxSizing: 'border-box',
                background: 'var(--bg)', border: `1px solid ${noteDirty ? '#0066d6' : 'rgba(0,100,200,0.18)'}`,
                borderRadius: 10, padding: '10px 12px', color: 'var(--text)',
                fontSize: 14, lineHeight: 1.6, resize: 'vertical',
                fontFamily: 'inherit', direction: 'rtl',
              }}
              placeholder={'מחיר סגירה 70,000\nטלפון 052-12345678\nמול אמיר.'}
            />
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 6 }}>
              {noteDirty && (
                <button
                  onClick={handleNoteSave}
                  disabled={noteSaving}
                  style={{
                    padding: '7px 18px', minHeight: 44, borderRadius: 8, border: 'none',
                    background: '#0066d6', color: '#fff', fontSize: 13,
                    fontWeight: 600, cursor: 'pointer', opacity: noteSaving ? 0.6 : 1,
                  }}
                >{noteSaving ? '...' : '💾 שמור הערה'}</button>
              )}
              {noteSaved && (
                <span role="status" style={{ fontSize: 11, color: '#177a33' }}>✅ נשמר</span>
              )}
            </div>
          </>
        ) : note ? (
          <div style={{
            background: 'var(--bg)', borderRadius: 10, padding: '10px 12px',
            fontSize: 14, color: 'var(--hint)', lineHeight: 1.6, direction: 'rtl',
            whiteSpace: 'pre-wrap',
          }}>{note}</div>
        ) : (
          <div style={{
            fontSize: 12, color: 'var(--text-muted)', fontStyle: 'italic',
            padding: '8px 0',
          }}>🔒 הערות אישיות — זמין למנויים</div>
        )}
      </div>
  )

  // Summary sections built here (they own state); SummaryTab adds the purely presentational ones.
  const summaryExtra = {
    model_count: modelCountCard,
    notes: notesCard,
    garage: garageCard,
    market: marketCard,
    costs: costsCard,
    levi: <LeviCard plate={plateNum} user={user} onNavigate={onNavigate} />,
    insurance: <InsuranceCard plate={plateNum} user={user} onNavigate={onNavigate} />,
    alerts: watchCard,
    pdf: pdfCard,
    compare: <CompareCard plate={plateNum} user={user} onNavigate={onNavigate} />,
  }

  // Full-report sections by id; order/visibility come from the admin layout (footer buttons stay last).
  const fullSections = {

    general: (
      <Sec title="📋 פרטים כלליים">
        <Row label="יצרן" value={make} />
        <Row label="דגם" value={model} />
        <Row label="רמת גימור" value={w.ramat_gimur} />
        <Row label="שנת ייצור" value={year} />
        <Row label="צבע" value={color} />
        <Row label="בעלות נוכחית" value={record.baalut} />
        <Row label="ארץ ייצור" value={w.tozeret_eretz_nm} />
        <Row label="יבואן" value={w.tozar} />
        <Row label="סוג מרכב" value={w.merkav} />
        <Row label="סוג תקינה" value={w.sug_tkina_nm} />
        <Row label="מסגרת (שלדה)" value={record.misgeret} />
        <Row label="דגם מנוע" value={record.degem_manoa} />
        <Row label="מספר מנוע" value={record.mispar_manoa} />
        <Row label="מקוריות" value={record.mkoriut_nm} />
        {record._personal_import && (
          <Row label="יבוא" value={record._personal_import.sug_yevu || 'יבוא אישי'} />
        )}
      </Sec>
    ),

    technical: (
      <Sec title="⚙️ מפרט טכני">
        <Row label="סוג דלק" value={record.sug_delek_nm} />
        <Row label="טכנולוגיית הנעה" value={w.technologiat_hanaa_nm} />
        <Row label="סוג הנעה" value={w.hanaa_nm} />
        <Row label='נפח מנוע (סמ"ק)' value={engineCc} />
        <Row label="כוח סוס" value={w.koah_sus} />
        <Row label="תיבת הילוכים" value={gearbox} />
        <Row label="סוג ממיר" value={w.sug_mamir_nm} />
        <Row label="מושבים" value={w.mispar_moshavim} />
        <Row label="דלתות" value={w.mispar_dlatot} />
        <Row label='משקל כולל (ק"ג)' value={weight} />
        <Row label='גובה (מ"מ)' value={height} />
        <Row label='גרירה עם בלמים (ק"ג)' value={towWith} />
        <Row label='גרירה ללא בלמים (ק"ג)' value={towWithout} />
      </Sec>
    ),

    wheels: (
      <Sec title="🔧 גלגלים וצמיגים">
        <Row label="צמיג קדמי" value={record.zmig_kidmi} />
        <Row label="צמיג אחורי" value={record.zmig_ahori || record.zmig_achori} />
        <Row label="עומס צמיג קדמי" value={record.kod_omes_tzmig_kidmi} />
        <Row label="עומס צמיג אחורי" value={record.kod_omes_tzmig_ahori} />
        <Row label="מהירות צמיג קדמי" value={record.kod_mehirut_tzmig_kidmi} />
        <Row label="מהירות צמיג אחורי" value={record.kod_mehirut_tzmig_ahori} />
        <Row label="וו גרירה" value={record.grira_nm} />
      </Sec>
    ),

    equipment: (
      <Sec title="🛋️ ציוד ונוחות">
        <Row label="מיזוג אוויר" value={yn(w.mazgan_ind)} />
        <Row label="הגה כוח" value={yn(w.hege_koah_ind)} />
        <Row label="חלונות חשמל"
          value={w.mispar_halonot_hashmal ? `${w.mispar_halonot_hashmal} חלונות` : null} />
        <Row label="גג פנורמי/שמש" value={yn(w.halon_bagg_ind)} />
        <Row label="חישוקי סגסוגת" value={yn(w.galgaley_sagsoget_kala_ind)} />
        <Row label="ארגז/תא מטען" value={yn(w.argaz_ind)} />
      </Sec>
    ),

    safety: (
      <Sec title="🛡️ בטיחות ופליטות">
        <Row label="ניקוד בטיחות" value={w.nikud_betihut} />
        <Row label="רמת ציוד בטיחותי" value={w.ramat_eivzur_betihuty} />
        <Row label="כריות אוויר"
          value={w.mispar_kariot_avir ? `${w.mispar_kariot_avir} כריות` : null} />
        <Row label="ABS" value={yn(w.abs_ind)} />
        <Row label="ESP" value={yn(w.bakarat_yatzivut_ind)} />
        <Row label="קבוצת זיהום" value={record.kvutzat_zihum || record.kvuzat_zihum} />
        <Row label="מדד ירוק" value={w.madad_yarok} />
        <Row label='CO₂ WLTP (גר/ק"מ)' value={w.CO2_WLTP || w.kamut_CO2} />
        <Row label="CO₂ NEDC" value={w.CO2_WLTP_NEDC} />
        <Row label="CO₂ בעיר" value={w.kamut_CO2_city} />
        <Row label="CO₂ בכביש" value={w.kamut_CO2_hway} />
        <Row label="NOX" value={w.NOX_WLTP || w.kamut_NOX} />
        <Row label="HC" value={w.HC_WLTP || w.kamut_HC} />
        <Row label="PM10" value={w.PM_WLTP || w.kamut_PM10} />
        <Row label="CO" value={w.CO_WLTP || w.kamut_CO} />
      </Sec>
    ),

    adas: (
      <Sec title="🤖 מערכות ADAS">
        <Row label="שמירת נתיב" value={yn(w.bakarat_stiya_menativ_ind)} />
        <Row label="בקרת סטייה אקטיבית" value={yn(w.bakarat_stiya_activ_s)} />
        <Row label="ניטור מרחק קדמי" value={yn(w.nitur_merhak_milfanim_ind)} />
        <Row label="זיהוי שטח עיוור" value={yn(w.zihuy_beshetah_nistar_ind)} />
        <Row label="בקרת שיוט אדפטיבית" value={yn(w.bakarat_shyut_adaptivit_ind)} />
        <Row label="בקרת מהירות ISA" value={yn(w.bakarat_mehirut_isa)} />
        <Row label="זיהוי הולכי רגל" value={yn(w.zihuy_holchey_regel_ind)} />
        <Row label="בלימת חירום אוטומטית" value={yn(w.maarechet_ezer_labalam_ind)} />
        <Row label="בלימה לפני הולכי רגל" value={yn(w.blimat_hirum_lifnei_holhei_regel_ofanaim)} />
        <Row label="בלימה אוטו' לאחור" value={yn(w.blima_otomatit_nesia_leahor)} />
        <Row label="מצלמת רוורס" value={yn(w.matzlemat_reverse_ind)} />
        <Row label="חיישני לחץ צמיגים" value={yn(w.hayshaney_lahatz_avir_batzmigim_ind)} />
        <Row label="חיישן עייפות נהג" value={yn(w.hayshaney_hagorot_ind)} />
        <Row label="זיהוי תמרורים" value={yn(w.zihuy_tamrurey_tnua_ind)} />
        <Row label="שליטה אוטו' בפנסי גבוה" value={yn(w.shlita_automatit_beorot_gvohim_ind)} />
        <Row label="התראת נסיעה קדימה" value={yn(w.teura_automatit_benesiya_kadima_ind)} />
        <Row label="זיהוי התקרבות מסוכנת" value={yn(w.zihuy_matzav_hitkarvut_mesukenet_ind)} />
        <Row label="זיהוי אופניים/קורקינט" value={yn(w.zihuy_rechev_do_galgali)} />
        <Row label="נעילת אלכוהול" value={yn(w.alco_lock)} />
        <Row label="מתח סולל" value={w.dg_metach_solela} />
      </Sec>
    ),

    history: (
      <Sec title="📅 היסטוריה ורישום">
        <Row label="רישום ראשון" value={fmtDate(record.rishum_rishon_dt)} />
        <Row label="עלייה לכביש" value={fmtDate(record.moed_aliya_lakvish)} />
        <Row label='ק"מ בטסט אחרון'
          value={km ? `${Number(km).toLocaleString('he-IL')} ק"מ` : null} />
        <Row label="טסט אחרון" value={fmtDate(record.mivchan_acharon_dt)} />
        <Row label="תוקף טסט" value={testStr} />
        <Row label="שינוי מבנה" value={yn(record.shinui_mivne_ind)} />
        <Row label="שינוי צבע" value={yn(record.shnui_zeva_ind)} />
        <Row label="שינוי צמיגים" value={yn(record.shinui_zmig_ind)} />
        <Row label="GAPAM" value={yn(record.gapam_ind)} />
        <Row label="תו נכה" value={record._tag_nache ? '✅ כן' : '❌ לא'} />
        {scrapped && <Row label="תאריך גרוטאה" value={fmtDate(scrapped)} />}
      </Sec>
    ),

    recalls: (
      <div className="card" style={{ marginBottom: 12 }}>
        <div style={{ fontWeight: 700, fontSize: 15, marginBottom: 10 }}>
          🔔 ריקולים{recalls.length > 0 ? ` (${recalls.length})` : ''}
          {recalls.length > 0 && (
            <span style={{ fontSize: 12, fontWeight: 400, color: 'var(--hint)', marginRight: 6 }}>
              {recallsByPlate ? '— ספציפי ללוחית' : '— לדגם'}
            </span>
          )}
        </div>
        {recalls.length === 0 ? (
          <div style={{ fontSize: 13, color: 'var(--hint)' }}>✅ לא נמצאו ריקולים</div>
        ) : recalls.map((r, i) => (
          <div key={i} style={{
            padding: '8px 0', borderBottom: i < recalls.length - 1 ? '1px solid rgba(0,100,200,0.1)' : 'none',
            fontSize: 13,
          }}>
            {recallsByPlate ? (
              <>
                <div style={{ fontWeight: 600 }}>
                  {r.TAARICH_PTICHA ? String(r.TAARICH_PTICHA).substring(0, 10) : ''}
                  {r.SUG_TAKALA ? ` · ${r.SUG_TAKALA}` : ''}
                </div>
                <div style={{ marginTop: 2 }}>{r.TEUR_TAKALA || ''}</div>
                {r.SUG_RECALL && <div style={{ color: 'var(--hint)', marginTop: 2 }}>סוג: {r.SUG_RECALL}</div>}
              </>
            ) : (
              <>
                <div style={{ fontWeight: 600 }}>{r.SHNAT_RECALL || ''}</div>
                <div style={{ marginTop: 2 }}>{r.TEUR_TAKALA || ''}</div>
                {r.OFEN_TIKUN && <div style={{ color: 'var(--hint)', marginTop: 2 }}>תיקון: {r.OFEN_TIKUN}</div>}
                {r.TELEPHONE && <div style={{ color: 'var(--hint)', marginTop: 2 }}>📞 {r.TELEPHONE}</div>}
              </>
            )}
          </div>
        ))}
      </div>
    ),
  }

  return (
    <div className="page">
      {onBack && <BackButton onClick={onBack} />}

      <PageBanners page="report" onNavigate={onNavigate} />

      {/* ── Header ── */}
      <div style={{ textAlign: 'center', marginBottom: 16 }}>
        <h1 style={{ fontSize: 12, fontWeight: 400, color: 'var(--hint)', marginBottom: 8 }}>דוח רכב</h1>
        <div style={{ display: 'flex', justifyContent: 'center', marginBottom: 10 }}>
          <LicensePlate plate={plateNum} size="lg" />
        </div>
        <div style={{ fontSize: 16, fontWeight: 600 }}>
          {[make, model, year].filter(Boolean).join(' · ')}
        </div>
        {color && <div style={{ fontSize: 13, color: 'var(--hint)', marginTop: 2 }}>{color}</div>}
        <div style={{
          display: 'inline-block', marginTop: 8, padding: '4px 14px', borderRadius: 20,
          background: statusColor + '14', color: statusColor, fontSize: 13, fontWeight: 600,
        }}>{statusLabel}</div>
      </div>

      {/* ── Tab bar ── */}
      <div role="tablist" aria-label="תצוגות הדוח" style={{
        display: 'flex', gap: 2, marginBottom: 16,
        background: 'rgba(0, 100, 200, 0.08)', borderRadius: 14, padding: 3,
      }}>
        {[
          { id: 'summary',  label: '✨ סיכום' },
          { id: 'full',     label: '📋 דוח מלא' },
          { id: 'transfer', label: '🔄 העברת בעלות' },
        ].map(tab => (
          <button key={tab.id} role="tab" aria-selected={activeTab === tab.id} onClick={() => setActiveTab(tab.id)} style={{
            flex: 1, padding: '9px 0', border: 'none', borderRadius: 11,
            fontSize: 14, fontWeight: 600, cursor: 'pointer', transition: 'all 0.15s',
            background: activeTab === tab.id ? '#fff' : 'transparent',
            color: activeTab === tab.id ? 'var(--text-main)' : 'var(--text-muted)',
            fontWeight: activeTab === tab.id ? 700 : 500,
            boxShadow: activeTab === tab.id ? '0 1px 4px rgba(0,0,0,0.12)' : 'none',
          }}>{tab.label}</button>
        ))}
      </div>

      {/* ── Flags (always visible) ── */}
      {flags.length > 0 && (
        <div style={{
          background: '#fff3cd22', border: `1px solid ${statusColor}55`,
          borderRadius: 10, padding: '10px 14px', marginBottom: 12, fontSize: 13,
        }}>
          {flags.map((f, i) => <div key={i} style={{ marginBottom: i < flags.length - 1 ? 4 : 0 }}>{f}</div>)}
        </div>
      )}

      {/* ══════════════ SUMMARY TAB ══════════════ */}
      {activeTab === 'summary' && (
        <SummaryTab
          record={record} ownership={ownership} recalls={recalls}
          make={make} model={model} year={year} color={color}
          km={km} testStr={testStr}
          score={score} order={layout.summary} extra={summaryExtra}
          w={w}
        />
      )}

      {activeTab === 'full' && <>

      {layout.full.map(id => <Fragment key={id}>{fullSections[id]}</Fragment>)}

      {/* ── Copy report ── */}
      <button className="btn btn-secondary" style={{ width: '100%', marginBottom: 12 }} onClick={handleCopy}>
        {copied ? <span role="status">✅ הועתק!</span> : '📋 העתק דוח'}
      </button>

      {/* ── Actions ── */}
      <button className="btn btn-secondary" style={{ marginBottom: 20 }}
        onClick={() => window.Telegram?.WebApp?.close()}>
        סגור
      </button>

      </> /* end full tab */}

      {/* ══════════════ TRANSFER TAB ══════════════ */}
      {activeTab === 'transfer' && (
        <div>
          {/* Hero */}
          <div style={{
            borderRadius: 16, padding: '20px 18px', marginBottom: 14,
            background: 'linear-gradient(135deg,#1e3a5f,#0f2942)',
            border: '1px solid #0066d633',
          }}>
            <div style={{ fontSize: 36, marginBottom: 8 }}>🔄</div>
            <div style={{ fontSize: 18, fontWeight: 800, marginBottom: 6, color: '#fff' }}>העברת בעלות אונליין</div>
            <div style={{ fontSize: 13, color: '#93c5fd', lineHeight: 1.6 }}>
              באמצעות האזור האישי של gov.il ניתן לבצע העברת בעלות על הרכב מהבית, ללא ביקור בדואר ישראל.
            </div>
          </div>

          {/* Requirements */}
          <div style={{ borderRadius: 14, padding: '14px 16px', marginBottom: 12, background: 'var(--bg2)' }}>
            <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 12 }}>📋 דרישות מוקדמות</div>
            {[
              ['👤', 'חשבון mygov', 'לשני הצדדים (מוכר וקונה) חייב להיות חשבון אישי ב-gov.il'],
              ['🚗', 'בעלות פרטית', 'השירות זמין רק לרכב בבעלות פרטית של אדם אחד בלבד (לא חברה)'],
              ['📱', 'זמינות בו-זמנית', 'המוכר והקונה חייבים להיות מחוברים ומאשרים בו-זמנית'],
            ].map(([icon, title, desc]) => (
              <div key={title} style={{
                display: 'flex', gap: 12, paddingBottom: 10,
                borderBottom: '1px solid rgba(0,100,200,0.12)', marginBottom: 10,
              }}>
                <span style={{ fontSize: 20, flexShrink: 0 }}>{icon}</span>
                <div>
                  <div style={{ fontWeight: 600, fontSize: 13 }}>{title}</div>
                  <div style={{ fontSize: 12, color: 'var(--hint)', marginTop: 2, lineHeight: 1.5 }}>{desc}</div>
                </div>
              </div>
            ))}
          </div>

          {/* Steps */}
          <div style={{ borderRadius: 14, padding: '14px 16px', marginBottom: 12, background: 'var(--bg2)' }}>
            <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 14 }}>🪜 שלבי התהליך</div>
            {[
              ['כניסה לאזור האישי', 'המוכר נכנס ל-gov.il → "רישיון רכב" → בוחר את הרכב → "העברת בעלות"'],
              ['הזנת פרטי הקונה', 'המוכר מזין את מספר ת.ז של הקונה ומאשר שהוא מעוניין למכור'],
              ['אישור הקונה', 'הקונה מקבל הודעה ומאשר את הרכישה דרך האזור האישי שלו'],
              ['תשלום אגרה', 'המוכר משלם את אגרת העברת הבעלות אונליין תוך 10 דקות'],
              ['סיום', 'הרישיון המעודכן נשלח לקונה במייל ובSMS — ללא ביקור בשום משרד'],
            ].map(([title, desc], i) => (
              <div key={i} style={{ display: 'flex', gap: 12, marginBottom: i < 4 ? 14 : 0 }}>
                <div style={{
                  width: 26, height: 26, borderRadius: '50%', flexShrink: 0,
                  background: 'linear-gradient(135deg,#1e40af,#0b6fc2)',
                  display: 'flex', alignItems: 'center', justifyContent: 'center',
                  fontSize: 13, fontWeight: 800, color: '#fff',
                }}>{i + 1}</div>
                <div>
                  <div style={{ fontWeight: 600, fontSize: 13 }}>{title}</div>
                  <div style={{ fontSize: 12, color: 'var(--hint)', marginTop: 2, lineHeight: 1.5 }}>{desc}</div>
                </div>
              </div>
            ))}
          </div>

          {/* Fees */}
          <div style={{ borderRadius: 14, padding: '14px 16px', marginBottom: 12, background: 'var(--bg2)' }}>
            <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 12 }}>💳 עלות האגרה</div>
            <div style={{ display: 'flex', gap: 10 }}>
              {[
                { label: 'רכב פרטי', price: '₪206' },
                { label: 'אופנוע', price: '₪61' },
              ].map(({ label, price }) => (
                <div key={label} style={{
                  flex: 1, textAlign: 'center', background: 'var(--bg)',
                  borderRadius: 10, padding: '12px 8px',
                }}>
                  <div style={{ fontSize: 22, fontWeight: 800, color: '#0066d6' }}>{price}</div>
                  <div style={{ fontSize: 12, color: 'var(--hint)', marginTop: 4 }}>{label}</div>
                </div>
              ))}
            </div>
          </div>

          {/* Warnings */}
          <div style={{
            borderRadius: 14, padding: '14px 16px', marginBottom: 14,
            background: '#975a1611', border: '1px solid #975a1633',
          }}>
            <div style={{ fontWeight: 700, fontSize: 14, marginBottom: 10 }}>⚠️ חשוב לדעת</div>
            {[
              'יש לשלם את האגרה תוך 10 דקות מסיום התהליך — אחרת הבקשה מתבטלת',
              'יש לסיים את כל התהליך (כולל אישור הקונה) תוך 60 דקות מתחילתו',
              'לאחר העברה מוצלחת — הקונה מקבל רישיון רכב מעודכן למייל',
            ].map((w, i) => (
              <div key={i} style={{
                display: 'flex', gap: 8, fontSize: 13, color: 'var(--hint)',
                marginBottom: i < 2 ? 8 : 0, lineHeight: 1.5,
              }}>
                <span style={{ flexShrink: 0 }}>•</span>
                <span>{w}</span>
              </div>
            ))}
          </div>

          {/* CTA */}
          <a
            href="https://www.gov.il/he/service/ownership-vehicles-transfer"
            target="_blank"
            rel="noopener noreferrer"
            style={{
              display: 'block', width: '100%', boxSizing: 'border-box',
              padding: '14px 0', marginBottom: 10,
              background: 'linear-gradient(135deg,#1e40af,#0b6fc2)',
              color: '#fff', borderRadius: 14,
              textAlign: 'center', fontSize: 15, fontWeight: 800,
              textDecoration: 'none',
            }}
          >
            לביצוע העברת בעלות ← gov.il
          </a>
          <div style={{ fontSize: 11, color: 'var(--hint)', textAlign: 'center', marginBottom: 20 }}>
            הקישור יפתח את אתר ממשלת ישראל בדפדפן
          </div>
        </div>
      )}

    </div>
  )
}
