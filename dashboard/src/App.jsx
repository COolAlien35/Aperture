import Keys from "./Keys"
import { useRef, useState } from 'react'
import { ArrowRight, LogOut, RefreshCw } from 'lucide-react'
import ApertureLogo from './components/ApertureLogo'
import MetricCard from './components/MetricCard'

function dollars(nano) {
  if (nano == null) return 'Pending'
  const digits = String(nano).padStart(10, '0')
  const fraction = digits.slice(-9).replace(/0+$/, '').padEnd(2, '0')
  return '$' + BigInt(digits.slice(0, -9)).toLocaleString('en-US') + '.' + fraction
}

export function Budget({ budget }) {
  if (!budget) return <p>No budget configured for this month.</p>
  const total = Object.values(budget).reduce((sum, amount) => sum + BigInt(amount), 0n)
  return <>
    <div className="metrics">
      <MetricCard label="Monthly budget" value={dollars(total)} />
      <MetricCard label="Settled" value={dollars(budget.settled)} />
      <MetricCard label="Reserved" value={dollars(budget.reserved)} />
      <MetricCard label="Available" value={dollars(budget.available)} />
    </div>
    <div className="bar" aria-hidden="true">
      {['settled', 'reserved'].map(name => <div key={name} className={name}
        style={{width: total ? Number(BigInt(budget[name]) * 10000n / total) / 100 + '%' : '0%'}} />)}
    </div>
  </>
}

export default function App() {
  const key = useRef('')
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [filter, setFilter] = useState({})

  function logout() {
    key.current = ''
    setData(null)
    setFilter({})
    setError('')
  }

  async function load(params) {
    setLoading(true)
    setError('')
    try {
      const response = await fetch('/api/v1/governance/dashboard?' + new URLSearchParams(params), {
        headers: {Authorization: 'Bearer ' + key.current},
        cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(10000)
      })
      if ([401, 403].includes(response.status)) {
        logout()
        setError(response.status === 403 ? 'A team lead or admin key is required.' : 'Invalid or revoked key.')
        return
      }
      if (!response.ok) {
        setError(response.status === 400 ? 'Page expired. Refresh the report.' : 'Report unavailable. Try again.')
        return
      }
      const result = await response.json()
      setData(result)
      setFilter({month: result.month, model: params.model || ''})
    } catch {
      setError('Could not load the report. Check the gateway connection.')
    } finally {
      setLoading(false)
    }
  }

  if (!data) return <main className="login">
    <ApertureLogo size={40} />
    <h1>Team usage</h1>
    <p>Sign in with your team lead or admin virtual key.</p>
    <form onSubmit={event => {
      event.preventDefault()
      key.current = event.currentTarget.elements.token.value.trim()
      event.currentTarget.reset()
      load({})
    }}>
      <label>Virtual key<input name="token" type="password" autoComplete="off" required /></label>
      <button disabled={loading}>{loading ? 'Connecting…' : 'Open dashboard'} <ArrowRight size={16}/></button>
    </form>
    {error && <p role="alert">{error}</p>}
  </main>

  return <main aria-busy={loading}>
    <header><ApertureLogo/><span>{data.team} · {data.role}</span>
      <button disabled={loading} onClick={logout}><LogOut size={15}/> Sign out</button></header>
    <section>
      <div className="row"><h1>Team usage</h1>
        <button disabled={loading} onClick={() => load(filter)}><RefreshCw size={15}/> Refresh</button>
      </div>
      <form className="row" key={JSON.stringify(filter)} onSubmit={event => {
        event.preventDefault()
        load(Object.fromEntries(new FormData(event.currentTarget)))
      }}>
        <label>UTC month<input required type="month" name="month" defaultValue={filter.month}/></label>
        <label>Usage model<input name="model" maxLength={128} placeholder="All models" defaultValue={filter.model}/></label>
        <button disabled={loading}>Apply</button>
      </form>
      {error && <p role="alert">{error}</p>}
      <h2>Budget · {data.month}</h2>
      <Budget budget={data.budget}/>
      <h2>Reported requests{filter.model && ' · ' + filter.model}</h2>
      <p role="status">{loading ? 'Loading…' : 'Read ' + new Date(data.read_at).toLocaleString()} · Reporting can lag behind the ledger.</p>
      {data.requests.length ? <div className="scroll"><table>
        <thead><tr>{['Time (UTC)', 'Request', 'Model', 'Outcome', 'Tokens', 'Charge', 'Reporting lag'].map(h => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{data.requests.map(row => <tr key={row.id}>
          <td>{new Date(row.time).toISOString().slice(5,19).replace('T',' ')}</td>
          <td><code>{row.id}</code></td><td>{row.model}</td><td>{row.status}</td>
          <td>{row.tokens}</td><td>{dollars(row.cost)}</td>
          <td>{row.reporting_lag_ms == null ? '—' : row.reporting_lag_ms + ' ms'}</td>
        </tr>)}</tbody>
      </table></div> : <p>No matching requests on this page.</p>}
      {data.next && <button disabled={loading} onClick={() => load({...filter, cursor:data.next})}>Next page <ArrowRight size={15}/></button>}
    </section>
    {data.role === "Admin" && <Keys credential={key} logout={logout}/>}
  </main>
}
