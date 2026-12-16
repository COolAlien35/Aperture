import { useState, type RefObject } from 'react'

const roles = ['Developer', 'Team Lead', 'Admin'] as const
type Role = typeof roles[number]
type KeyInfo = {
  id: string
  role: Role
  active: boolean
  current: boolean
  limit_nano: string | null
}
type KeyListProps = {
  items: KeyInfo[]
  busy: boolean
  change: (item: KeyInfo, role?: Role) => void
  setLimit: (item: KeyInfo, limit: string | null) => void
}
type KeyRequest =
  | [method: 'GET']
  | [method: 'POST', id: '', body: {role: Role}]
  | [method: 'PATCH', id: string, body: {role: Role; expected_role: Role}]
  | [method: 'DELETE', id: string]
  | [method: 'PUT', id: string, body: {limit_nano: string | null; expected_limit_nano: string | null}]

function selectedRole(value: string): Role {
  const role = roles.find(option => option === value)
  if (!role) throw new Error('Invalid role')
  return role
}

export function nanoAmount(value: string) {
  if (!value) return null
  const [whole, fraction = ''] = value.split('.')
  return BigInt(whole + fraction.padEnd(9, '0')).toString()
}

function displayLimit(value: string | null) {
  if (value == null) return ''
  const digits = value.padStart(10, '0')
  return (digits.slice(0, -9) + '.' + digits.slice(-9)).replace(/0+$/, '').replace(/\.$/, '')
}

export function KeyList({ items, busy, change, setLimit }: KeyListProps) {
  if (!items.length) return <p>No keys reported yet. Refresh after the index updates.</p>
  return <div className="scroll"><table>
    <thead><tr><th>Key identifier</th><th>Role</th><th>Monthly limit (USD)</th><th>Status</th><th>Actions</th></tr></thead>
    <tbody>{items.map(item => {
      const editable = item.active && !item.current
      return <tr key={item.id}>
        <td><code title={item.id}>{item.id.slice(0, 15)}…{item.id.slice(-6)}</code></td>
        <td>{editable ? <select aria-label={'Role for ' + item.id} value={item.role} disabled={busy}
          onChange={event => change(item, selectedRole(event.target.value))}>
          {roles.map(role => <option key={role}>{role}</option>)}
        </select> : item.role}</td>
        <td>{editable ? <form className="row" key={item.limit_nano ?? 'none'} onSubmit={event => {
          event.preventDefault()
          const value = new FormData(event.currentTarget).get('amount')
          if (typeof value !== 'string') return
          const limit = nanoAmount(value)
          if (limit === (item.limit_nano ?? null)) return
          const label = limit === null ? 'Remove monthly limit' : 'Set monthly limit to $' + value
          if (window.confirm(label + ' for key ending in ' + item.id.slice(-6) + '?')) setLimit(item, limit)
        }}>
          <input aria-label={'Monthly USD limit for ' + item.id} name="amount" inputMode="decimal"
            defaultValue={displayLimit(item.limit_nano)} placeholder="Team limit only"
            pattern="[0-9]{1,9}([.][0-9]{1,9})?" title="USD with up to nine decimal places"/>
          <button disabled={busy}>Save</button>
        </form> : displayLimit(item.limit_nano) || 'Team limit only'}</td>
        <td>{item.active ? 'Active' : 'Revoked'}</td>
        <td>{item.current ? 'Current key' : editable &&
          <button disabled={busy} onClick={() => change(item)}>Revoke</button>}</td>
      </tr>
    })}</tbody>
  </table></div>
}

export default function Keys({ credential, logout }: { credential: RefObject<string>; logout: () => void }) {
  const [items, setItems] = useState<KeyInfo[] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [secret, setSecret] = useState('')
  const [role, setRole] = useState<Role>('Developer')

  async function execute(...[method, id, body]: KeyRequest) {
    setBusy(true)
    setError('')
    try {
      const response = await fetch('/api/v1/governance/keys' + (id ? '/' + id : '') + (method === 'PUT' ? '/limit' : ''), {
        method, cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(10000),
        headers: {Authorization: 'Bearer ' + credential.current, 'Content-Type': 'application/json'},
        ...(body ? {body: JSON.stringify(body)} : {})
      })
      if ([401, 403].includes(response.status)) return logout()
      if (response.status === 409 && method === 'PUT') {
        setError('Limit conflicts with existing commitments or a recent edit. Refresh keys and check the balance.')
        return
      }
      if (!response.ok) throw new Error()
      if (method === 'GET') {
        const keys: KeyInfo[] = await response.json()
        setItems(keys)
      } else if (method === 'POST') {
        const result: Pick<KeyInfo, 'id' | 'role'> & {token: string} = await response.json()
        setSecret(result.token)
        setItems(current => [{id: result.id, role: result.role, active: true, current: false, limit_nano: null}, ...(current ?? [])])
      } else {
        const result: Partial<KeyInfo> = await response.json()
        setItems(current => current?.map(item => item.id === id ? {...item, ...result} : item) ?? null)
      }
    } catch {
      setError(method === 'GET' ? 'Key list unavailable.' : 'Change unconfirmed. Refresh the list before retrying.')
    } finally {
      setBusy(false)
    }
  }

  function change(item: KeyInfo, next?: Role) {
    const action = next ? 'Change role to ' + next + ' for' : 'Revoke'
    if (!window.confirm(action + ' key ending in ' + item.id.slice(-6) + '?')) return
    if (next) execute('PATCH', item.id, {role: next, expected_role: item.role})
    else execute('DELETE', item.id)
  }

  return <section>
    <div className="row"><h2>Virtual keys</h2>
      <button disabled={busy} onClick={() => execute('GET')}>{items ? 'Refresh keys' : 'Manage keys'}</button>
    </div>
    {error && <p role="alert">{error}</p>}
    {busy && <p role="status">Updating keys…</p>}
    {items && <>
      <form className="row" onSubmit={event => {
        event.preventDefault()
        if (window.confirm('Issue a new ' + role + ' key?')) execute('POST', '', {role})
      }}>
        <label>New key role<select value={role} onChange={event => setRole(selectedRole(event.target.value))}>
          {roles.map(name => <option key={name}>{name}</option>)}
        </select></label>
        <button disabled={busy || Boolean(secret)}>Create key</button>
      </form>
      {secret && <div className="secret">
        <label>Copy this key now. It is shown once.
          <input readOnly value={secret} onFocus={event => event.target.select()}/>
        </label>
        <button onClick={() => setSecret('')}>Dismiss</button>
      </div>}
      <p>Clear a monthly limit to use only the team budget. Zero blocks new paid requests.</p>
      <KeyList items={items} busy={busy} change={change}
        setLimit={(item, limit) => execute('PUT', item.id, {
          limit_nano: limit, expected_limit_nano: item.limit_nano ?? null
        })}/>
    </>}
  </section>
}
