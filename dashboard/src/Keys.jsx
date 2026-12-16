import { useState } from 'react'

const roles = ['Developer', 'Team Lead', 'Admin']

export function KeyList({ items, busy, change }) {
  if (!items.length) return <p>No keys reported yet. Refresh after the index updates.</p>
  return <div className="scroll"><table>
    <thead><tr><th>Key identifier</th><th>Role</th><th>Status</th><th>Actions</th></tr></thead>
    <tbody>{items.map(item => {
      const editable = item.active && !item.current
      return <tr key={item.id}>
        <td><code title={item.id}>{item.id.slice(0, 15)}…{item.id.slice(-6)}</code></td>
        <td>{editable ? <select aria-label={'Role for ' + item.id} value={item.role} disabled={busy}
          onChange={event => change(item, event.target.value)}>
          {roles.map(role => <option key={role}>{role}</option>)}
        </select> : item.role}</td>
        <td>{item.active ? 'Active' : 'Revoked'}</td>
        <td>{item.current ? 'Current key' : editable &&
          <button disabled={busy} onClick={() => change(item)}>Revoke</button>}</td>
      </tr>
    })}</tbody>
  </table></div>
}

export default function Keys({ credential, logout }) {
  const [items, setItems] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [secret, setSecret] = useState('')
  const [role, setRole] = useState('Developer')

  async function execute(method, id = '', body) {
    setBusy(true)
    setError('')
    try {
      const response = await fetch('/api/v1/governance/keys' + (id ? '/' + id : ''), {
        method, cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(10000),
        headers: {Authorization: 'Bearer ' + credential.current, 'Content-Type': 'application/json'},
        ...(body ? {body: JSON.stringify(body)} : {})
      })
      if ([401, 403].includes(response.status)) return logout()
      if (!response.ok) throw new Error()
      const result = await response.json()
      if (method === 'GET') setItems(result)
      else if (method === 'POST') {
        setSecret(result.token)
        setItems(current => [{id: result.id, role: result.role, active: true}, ...current])
      } else {
        setItems(current => current.map(item => item.id === id ? {...item, ...result} : item))
      }
    } catch {
      setError(method === 'GET' ? 'Key list unavailable.' : 'Change unconfirmed. Refresh the list before retrying.')
    } finally {
      setBusy(false)
    }
  }

  function change(item, next) {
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
        <label>New key role<select value={role} onChange={event => setRole(event.target.value)}>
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
      <KeyList items={items} busy={busy} change={change}/>
    </>}
  </section>
}
