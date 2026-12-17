import { ArrowDown, ArrowRight, CalendarDays, ClipboardList, ExternalLink, History, Plus, RefreshCw, Settings2, Trash2, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { api } from './api'
import type { Execution, Platform, Preferences, Workflow } from './model'
import { dateLabel, isPending, nodeInfo, platforms, sourceLabel, stepLabel } from './model'
import { Badge, Button, Empty, Label, Tile } from './ui'

export function Page({ title, description, actions, children }: {
  title: string; description: string; actions?: ReactNode; children: ReactNode
}) {
  return <main className="page">
    <header className="page-heading"><div><h1>{title}</h1><p>{description}</p></div>{actions}</header>
    {children}
  </main>
}

type WorkflowPageProps = {
  workflows: Workflow[]; error: string; add: () => void; edit: (workflow: Workflow, platform?: Platform) => void
  remove: (workflow: Workflow) => void; busy: boolean; publicDemo?: boolean
}

export function WorkflowsPage({ workflows, error, add, edit, remove, busy, publicDemo }: WorkflowPageProps) {
  return <Page title="Saved workflows" description="Manage the channels and destinations in your release automations."
    actions={!publicDemo && <Button variant="default" onClick={add}><Plus size={17} /> New workflow</Button>}>
    {error && <div className="inline-error">{error}</div>}
    {!workflows.length ? <Empty title="No saved workflows" action={<Button onClick={add}><Plus size={15} /> Create workflow</Button>}>
      Set up a YouTube trigger and connect your first destination.
    </Empty> : <div className="table-shell"><table>
      <thead><tr><th>Workflow</th><th>YouTube channel</th><th>Destinations</th><th>Status</th><th>Last execution</th><th><span className="sr-only">Actions</span></th></tr></thead>
      <tbody>{workflows.map(workflow => <tr key={workflow.id}>
        <td><button className="table-link" onClick={() => edit(workflow)}>{workflow.name}</button></td>
        <td>{workflow.channel_name || '—'}</td>
        <td><div className="platform-icons">{platforms.filter(key => workflow.destinations[key].configured).map(key => (
          <span title={`${nodeInfo[key].title} · ${workflow.destinations[key].enabled ? 'enabled' : 'disabled'}`} key={key}><Tile node={key} /></span>
        ))}{platforms.every(key => !workflow.destinations[key].configured) && '—'}</div></td>
        <td><div className="table-status"><Badge status={workflow.active ? 'active' : 'inactive'}>{workflow.active ? 'Active' : 'Inactive'}</Badge>
          {workflow.active && <Badge status={workflow.subscription.status} />}</div></td>
        <td>{dateLabel(workflow.last_execution?.created_at)}</td>
        <td><div className="row-actions"><Button onClick={() => edit(workflow)}>Edit <ArrowRight size={14} /></Button>
          {!publicDemo && <Button variant="ghost" aria-label={`Delete ${workflow.name}`} title="Delete workflow" disabled={busy} onClick={() => remove(workflow)}><Trash2 size={15} /></Button>}
        </div></td>
      </tr>)}</tbody>
    </table></div>}
  </Page>
}

export function HistoryPage({ openRun, refreshKey }: { openRun: (id: number) => void; refreshKey: number }) {
  const [rows, setRows] = useState<Execution[]>([])
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [source, setSource] = useState('all')
  const [busy, setBusy] = useState(true)
  const [hasMore, setHasMore] = useState(false)
  const [reload, setReload] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    api.runs(undefined, controller.signal).then(data => {
      setRows(data); setHasMore(data.length === 50); setError('')
    }).catch((err: Error) => { if (!controller.signal.aborted) setError(err.message) })
      .finally(() => { if (!controller.signal.aborted) setBusy(false) })
    return () => controller.abort()
  }, [refreshKey, reload])
  const filtered = rows.filter(row => (source === 'all' || row.source === source)
    && `${row.title} ${row.workflow_name}`.toLowerCase().includes(search.trim().toLowerCase()))

  async function showMore() {
    setBusy(true)
    try {
      const data = await api.runs(rows.at(-1)?.id)
      setRows(previous => [...previous, ...data])
      setHasMore(data.length === 50)
    } catch (err) {
      setError((err as Error).message)
    } finally { setBusy(false) }
  }

  return <Page title="Execution history" description="Inspect every upload, test run, and destination delivery."
    actions={<Button onClick={() => { setBusy(true); setReload(value => value + 1) }} disabled={busy}><RefreshCw size={16} /> Refresh</Button>}>
    <div className="filter-bar">
      <input aria-label="Search executions" placeholder="Search video or workflow…" value={search} onChange={event => setSearch(event.target.value)} />
      <select aria-label="Event source" value={source} onChange={event => setSource(event.target.value)}>
        <option value="all">All sources</option><option value="websub">WebSub</option><option value="rss">RSS</option><option value="test">Test</option>
      </select>
    </div>
    {error && <div className="inline-error" role="alert">{error}</div>}
    {!filtered.length ? <Empty title={busy ? 'Loading executions…' : rows.length ? 'No matching executions' : 'No executions yet'}>
      {rows.length ? 'Change the search or source filter.' : 'Run a test in the builder or activate a workflow to capture new uploads.'}
    </Empty> : <div className="table-shell"><table>
      <thead><tr><th>Video</th><th>Workflow</th><th>Source</th><th>Time</th><th>Discord</th><th>Telegram</th><th>Status</th></tr></thead>
      <tbody>{filtered.map(row => <tr key={row.id}>
        <td><button className="table-link thumbnail-cell" onClick={() => openRun(row.id)}>
          <img src={row.thumbnail_url} alt="" loading="lazy" /><span>{row.title}</span></button></td>
        <td>{row.workflow_name}</td><td>{sourceLabel[row.source]}</td><td>{dateLabel(row.created_at)}</td>
        {platforms.map(platform => <td key={platform}>{row.deliveries[platform] ? <Badge status={row.deliveries[platform]!.status} /> : '—'}</td>)}
        <td><button className="plain-button" onClick={() => openRun(row.id)} aria-label={`Inspect execution ${row.id}`}><Badge status={row.status} /></button></td>
      </tr>)}</tbody>
    </table></div>}
    {hasMore && <Button className="load-more" disabled={busy} onClick={() => void showMore()}><ArrowDown size={15} /> Load more</Button>}
  </Page>
}

export function IntegrationsPage({ workflows, edit, add, preferences }: Pick<WorkflowPageProps, 'workflows' | 'edit' | 'add'> & {
  preferences: Preferences | null
}) {
  const [selected, setSelected] = useState<number | null>(null)
  const workflow = workflows.find(item => item.id === selected) || workflows[0]
  const publicDemo = preferences?.public_demo
  return <Page title="Integrations" description={publicDemo ? 'Manage the destinations enabled in your demo workflow.' : 'Connect the services that publish and receive your release announcements.'}
    actions={workflows.length > 0 ? <select className="workflow-select" aria-label="Workflow for integration settings" value={workflow?.id ?? ''} onChange={event => setSelected(Number(event.target.value))}>
      {workflows.map(item => <option key={item.id} value={item.id ?? ''}>{item.name}</option>)}
    </select> : <Button onClick={add}><Plus size={17} /> New workflow</Button>}>
    <div className="integration-grid">
      <article className="integration-card"><Tile node="youtube" large /><h2>YouTube</h2>
        <p>Resolve a public channel ID to watch its uploads. {preferences?.handle_lookup ? 'You can also enter a channel handle.' : 'Find the UC… channel ID in the YouTube channel URL.'}</p>
        <div>{workflow?.channel_id ? <Badge status="configured">Channel set</Badge> : <Badge status="inactive">Needs setup</Badge>}</div>
        <Button onClick={() => workflow ? edit(workflow) : add()}>Open workflow <ArrowRight size={14} /></Button>
      </article>
      {platforms.map(platform => {
        const destination = workflow?.destinations[platform]
        return <article className="integration-card" key={platform}><Tile node={platform} large /><h2>{nodeInfo[platform].title}</h2>
          <p>{destination?.personal ? 'Using credentials saved in your workspace.'
            : destination?.preconfigured ? 'Using a preconfigured demo destination.'
            : platform === 'discord' ? 'Copy an incoming webhook from the channel’s Integrations settings.' : 'Create a bot in BotFather. Add it to the channel with permission to post, then enter the bot token and chat ID.'}</p>
          <div><Badge status={destination?.tested_at ? 'delivered' : destination?.configured ? 'configured' : 'inactive'}>
            {destination?.tested_at ? 'Test confirmed' : destination?.configured ? 'Configured' : 'Needs setup'}
          </Badge></div>
          <Button onClick={() => workflow ? edit(workflow, platform) : add()}>{workflow ? 'Configure and test' : 'Create workflow'} <ArrowRight size={14} /></Button>
        </article>
      })}
    </div>
  </Page>
}

export function SettingsPage({ preferences, save, busy, error }: {
  preferences: Preferences; save: (values: Pick<Preferences, 'poll_interval_minutes' | 'default_template'>) => void; busy: boolean; error: string
}) {
  const [interval, setInterval] = useState(String(preferences.poll_interval_minutes))
  const [template, setTemplate] = useState(preferences.default_template)
  function submit(event: FormEvent) {
    event.preventDefault()
    save({ poll_interval_minutes: Number(interval), default_template: template })
  }
  return <Page title="Settings" description="Manage the fallback schedule and defaults for new workflows.">
    <form className="settings-form" onSubmit={submit}>
      {error && <div className="inline-error" role="alert">{error}</div>}
      <section><h2><Settings2 size={18} /> Detection</h2>
        <div className="field"><Label htmlFor="polling">RSS polling interval (minutes)</Label>
          <input id="polling" type="number" min={1} max={1440} required value={interval} onChange={event => setInterval(event.target.value)} />
          <p className="field-hint">WebSub remains the primary trigger. Last fallback scan: {dateLabel(preferences.last_poll_at)}.</p></div>
        <div className="table-status"><Badge status={preferences.websub_available ? 'configured' : 'inactive'}>{preferences.websub_available ? 'HTTPS callback configured' : 'HTTPS callback missing'}</Badge>
          <Badge status={preferences.handle_lookup ? 'configured' : 'inactive'}>{preferences.handle_lookup ? 'Handle lookup enabled' : 'Handle lookup disabled'}</Badge></div>
      </section>
      <section><h2><ClipboardList size={18} /> Notification defaults</h2>
        <div className="field"><Label htmlFor="default-template">Default announcement template</Label>
          <textarea id="default-template" required maxLength={4000} rows={5} value={template} onChange={event => setTemplate(event.target.value)} /></div>
      </section>
      <Button type="submit" variant="default" disabled={busy}>Save settings</Button>
    </form>
  </Page>
}

export function RunDialog({ id, close, onRetry }: { id: number; close: () => void; onRetry: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [run, setRun] = useState<Execution | null>(null)
  const [error, setError] = useState('')
  const [retrying, setRetrying] = useState<Platform | null>(null)
  useEffect(() => { dialog.current?.showModal() }, [])
  useEffect(() => {
    const controller = new AbortController()
    async function get() {
      try { setRun(await api.run(id, controller.signal)) }
      catch (err) { if (!controller.signal.aborted) setError((err as Error).message) }
    }
    void get()
    const timer = window.setInterval(() => void get(), 1600)
    return () => { controller.abort(); window.clearInterval(timer) }
  }, [id])

  async function retry(platform: Platform) {
    if (run?.deliveries[platform]?.status === 'uncertain' &&
      !window.confirm('The previous message may have arrived. Check the destination before retrying. Queue another attempt?')) return
    setRetrying(platform); setError('')
    try { setRun(await api.retry(id, platform)); onRetry() }
    catch (err) { setError((err as Error).message) }
    finally { setRetrying(null) }
  }

  return <dialog className="run-dialog" ref={dialog} onClose={close} onClick={event => { if (event.target === event.currentTarget) close() }}>
    <article>
      <header><span><History size={17} /> Execution #{id}</span><Button variant="ghost" onClick={close} aria-label="Close execution"><X size={19} /></Button></header>
      {error && <div className="inline-error" role="alert">{error}</div>}
      {run ? <>
        <div className="run-video"><img src={run.thumbnail_url} alt="" /><div><h2>{run.title}</h2><p>{run.workflow_name} · {sourceLabel[run.source]}{run.synthetic && ' · Synthetic upload'}</p>
          <p><CalendarDays size={13} /> {dateLabel(run.created_at)}</p><Badge status={run.status} /></div></div>
        <h3>Processing steps</h3>
        <ol className="run-steps">{Object.entries(stepLabel).map(([key, label]) => {
          const step = run.steps[key]
          return <li key={key}><span>{label}</span>{step ? <Badge status={step.status} /> : run.current_step === key && isPending(run.status) ? <Badge status="running" /> : <small>—</small>}</li>
        })}</ol>
        {run.message && <><h3>{run.status === 'dry_run' ? 'Dry-run preview' : run.demo_delivery ? 'Template preview' : 'Announcement'}</h3><div className="run-message">{run.message}</div></>}
        <h3>Notification delivery</h3>
        {run.demo_delivery && <p>{run.demo_delivery.reason || 'Live demo delivery uses a fixed announcement.'}</p>}
        {platforms.map(platform => {
          const delivery = run.deliveries[platform]
          const offered = !run.demo_delivery && run.workflow_id && (delivery?.status === 'failed' || delivery?.status === 'uncertain')
          return <section key={platform} className="run-destination"><div className="run-destination-header">
            <Tile node={platform} /><strong>{nodeInfo[platform].title}</strong><Badge status={delivery?.status ?? 'skipped'} />
            {offered && <Button onClick={() => void retry(platform)} disabled={retrying !== null}><RefreshCw size={14} /> Retry</Button>}
          </div>{delivery?.error && <p>{delivery.error}</p>}
            {delivery?.status === 'retrying' && <p>Next attempt {dateLabel(delivery.next_attempt_at)}.</p>}
            {delivery && delivery.attempts.length > 0 && <details><summary>{delivery.attempts.length} {delivery.attempts.length === 1 ? 'attempt' : 'attempts'}</summary>
              <ol>{delivery.attempts.map((attempt, index) => <li key={`${attempt.at}-${index}`}>{dateLabel(attempt.at)} · {attempt.status}{attempt.http_status && ` · HTTP ${attempt.http_status}`}{attempt.error && ` · ${attempt.error}`}</li>)}</ol>
            </details>}
          </section>
        })}
        <a className="external-link" href={run.video_url} target="_blank" rel="noreferrer">Watch on YouTube <ExternalLink size={14} /></a>
      </> : <p>{error ? 'Execution unavailable.' : 'Loading execution…'}</p>}
    </article>
  </dialog>
}
