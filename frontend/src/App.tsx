import {
  ArrowRight, ChevronRight, CircleHelp, FolderOpen, History, Link2, LoaderCircle, LockKeyhole,
  Pencil, Plus, Power, RotateCcw, Save, Settings2, Workflow as WorkflowIcon, X,
} from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api, setToken } from './api'
import Flow from './Flow'
import Inspector from './Inspector'
import { HistoryPage, IntegrationsPage, Page, RunDialog, SettingsPage, WorkflowsPage } from './Pages'
import type { Credentials, Execution, Layout, NodeId, Platform, Preferences, Workflow } from './model'
import { blank, isPending, platforms } from './model'
import { Badge, Button, Label, Logo } from './ui'

const routes = [
  { id: 'builder', label: 'Workflow builder', icon: WorkflowIcon },
  { id: 'workflows', label: 'Saved workflows', icon: FolderOpen },
  { id: 'history', label: 'Execution history', icon: History },
  { id: 'integrations', label: 'Integrations', icon: Link2 },
  { id: 'settings', label: 'Settings', icon: Settings2 },
] as const
type Route = typeof routes[number]['id']
const starterTemplate = 'New on YouTube: {{video_title}} by {{channel_name}}!\n\nWatch here: {{video_url}}'
const sessionWorkflow = 'ytrelay-open-workflow'
function currentRoute(): Route {
  const segment = location.hash.slice(1) || location.pathname.split('/')[1]
  return routes.find(route => route.id === segment)?.id ?? 'builder'
}

export default function App() {
  const [route, setRoute] = useState<Route>(currentRoute)
  const [workflow, setWorkflow] = useState<Workflow>(() => blank(starterTemplate))
  const [workflows, setWorkflows] = useState<Workflow[]>([])
  const [preferences, setPreferences] = useState<Preferences | null>(null)
  const [selected, setSelected] = useState<NodeId | null>(null)
  const [creds, setCreds] = useState<Partial<Record<Platform, Credentials & { clear?: boolean }>>>({})
  const [execution, setExecution] = useState<Execution | null>(null)
  const [openRun, setOpenRun] = useState<number | null>(null)
  const [refreshKey, setRefreshKey] = useState(0)
  const [busy, setBusy] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [auth, setAuth] = useState(false)
  const [token, setTokenInput] = useState('')
  const [initialized, setInitialized] = useState(false)
  const [loading, setLoading] = useState(true)
  const initializedRef = useRef(false)
  const titleInput = useRef<HTMLInputElement>(null)
  const publicDemo = preferences?.public_demo === true
  const workspaceWorkflows = publicDemo ? [workflow] : workflows

  const loadWorkspace = useCallback(async (signal?: AbortSignal) => {
    if (await api.mode(signal)) {
      const { workflow, settings } = await api.demoWorkspace(signal)
      setWorkflow(workflow)
      setPreferences(settings)
      setAuth(false)
      initializedRef.current = true
      setInitialized(true)
      return
    }
    const [saved, settings] = await Promise.all([api.workflows(signal), api.settings(signal)])
    setWorkflows(saved)
    setPreferences(settings)
    if (!initializedRef.current) {
      const previous = saved.find(item => String(item.id) === sessionStorage.getItem(sessionWorkflow))
      setWorkflow(previous || blank(settings.default_template))
      initializedRef.current = true
      setInitialized(true)
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    const onAuth = () => setAuth(true)
    const onHash = () => { setRoute(currentRoute()); setError('') }
    window.addEventListener('hashchange', onHash)
    window.addEventListener('ytrelay-auth-required', onAuth)
    loadWorkspace(controller.signal).catch((err: Error) => { if (!controller.signal.aborted) setError(err.message) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => {
      controller.abort()
      window.removeEventListener('hashchange', onHash)
      window.removeEventListener('ytrelay-auth-required', onAuth)
    }
  }, [loadWorkspace])

  const workflowId = workflow.id
  const monitoring = workflow.active || isPending(execution?.status)
  useEffect(() => {
    if (!workflowId || auth) return
    const controller = new AbortController()
    let inFlight = false
    async function refresh() {
      if (inFlight) return
      inFlight = true
      try {
        const status = await api.workflow(workflowId!, controller.signal)
        setWorkflow(previous => previous.id === workflowId ? {
          ...previous, active: status.active, subscription: status.subscription, last_execution: status.last_execution,
          monitoring_until: status.monitoring_until,
          destinations: {
            discord: { ...previous.destinations.discord, tested_at: status.destinations.discord.tested_at },
            telegram: { ...previous.destinations.telegram, tested_at: status.destinations.telegram.tested_at },
          },
        } : previous)
        if (status.last_execution) {
          const next = await api.run(status.last_execution.id, controller.signal)
          if (!controller.signal.aborted) setExecution(next)
        }
      } catch (err) {
        if (!controller.signal.aborted) setError((err as Error).message)
      } finally { inFlight = false }
    }
    void refresh()
    const timer = monitoring ? window.setInterval(() => void refresh(), isPending(execution?.status) ? 740 : 2500) : undefined
    return () => { controller.abort(); window.clearInterval(timer) }
  }, [workflowId, monitoring, execution?.status, auth])

  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => setNotice(''), 4500)
    return () => window.clearTimeout(timer)
  }, [notice])

  function navigate(next: Route) {
    setRoute(next)
    setError('')
    if (location.hash.slice(1) !== next) location.hash = next
    if (initializedRef.current && !publicDemo && (next === 'workflows' || next === 'integrations' || next === 'settings')) {
      loadWorkspace().catch((err: Error) => setError(err.message))
    }
  }

  function choose(next: NodeId | null) { setError(''); setSelected(next) }

  function assign(workflow: Workflow, platform?: Platform) {
    setWorkflow(workflow)
    setExecution(null)
    setCreds({})
    setDirty(false)
    setSelected(platform ?? null)
    if (workflow.id) sessionStorage.setItem(sessionWorkflow, String(workflow.id))
    else sessionStorage.removeItem(sessionWorkflow)
    navigate('builder')
  }

  function newWorkflow() {
    if (dirty && !window.confirm('Discard the unsaved workflow edits?')) return
    assign(blank(preferences?.default_template || starterTemplate))
    requestAnimationFrame(() => { titleInput.current?.focus(); titleInput.current?.select() })
  }

  function edit(saved: Workflow, platform?: Platform) {
    if (saved.id === workflow.id) { choose(platform ?? null); navigate('builder'); return }
    if (dirty && !window.confirm('Discard the unsaved workflow edits?')) return
    assign(saved, platform)
  }

  async function perform(action: () => Promise<void>) {
    if (busy) return
    setBusy(true); setError(''); setNotice('')
    try { await action() }
    catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  async function persist(always = false) {
    if (!always && !dirty && workflow.id) return workflow
    const saved = await api.save(workflow.id, {
      name: workflow.name, channel_id: workflow.channel_id, template: workflow.template, layout: workflow.layout,
      destinations: {
        discord: { enabled: workflow.destinations.discord.enabled, ...creds.discord },
        telegram: { enabled: workflow.destinations.telegram.enabled, ...creds.telegram },
      },
    })
    setWorkflow(saved)
    setCreds({})
    setDirty(false)
    if (saved.id) sessionStorage.setItem(sessionWorkflow, String(saved.id))
    return saved
  }

  function save() { void perform(async () => { await persist(true); setNotice('Workflow saved.') }) }
  function setLayout(layout: Layout) { setWorkflow(previous => ({ ...previous, layout })); setDirty(true) }
  function changeTemplate(template: string) { setWorkflow(previous => ({ ...previous, template })); setDirty(true) }
  function changeCredentials(platform: Platform, values: Credentials & { clear?: boolean }) {
    setCreds(previous => ({ ...previous, [platform]: values })); setDirty(true)
  }

  function setPlatform(platform: Platform, enabled: boolean) {
    setWorkflow(previous => ({ ...previous,
      destinations: { ...previous.destinations, [platform]: { ...previous.destinations[platform], enabled } },
    }))
    setDirty(true)
  }

  function resolve(value: string) {
    void perform(async () => {
      const channel = await api.resolve(value)
      setWorkflow(previous => ({ ...previous, channel_id: channel.channel_id, channel_name: channel.channel_name }))
      setDirty(true)
      setNotice(`Found ${channel.channel_name}.`)
    })
  }

  function clearChannel() {
    setWorkflow(previous => ({ ...previous, channel_id: null, channel_name: null }))
    setDirty(true)
  }

  function activate() {
    void perform(async () => {
      const saved = workflow.active ? workflow : await persist()
      const updated = await api.activate(saved.id!, !workflow.active)
      setWorkflow(previous => workflow.active
        ? { ...previous, active: updated.active, subscription: updated.subscription, last_execution: updated.last_execution, monitoring_until: updated.monitoring_until }
        : updated)
      if (!updated.active) setNotice(publicDemo ? 'Monitoring stopped.' : 'Workflow deactivated.')
      else setNotice(updated.subscription.status === 'subscribed' ? 'WebSub is subscribed.' : 'Waiting for Google to verify WebSub.')
    })
  }

  function runTest(platform?: Platform) {
    void perform(async () => {
      const saved = await persist()
      const run = await (platform ? api.testDemoConnection(saved.id!, platform) : api.test(saved.id!))
      setExecution(run)
      setWorkflow(previous => ({ ...previous, last_execution: run }))
      if (platform) setOpenRun(run.id)
      if (run.demo_delivery) setNotice(run.demo_delivery.reason || 'Synthetic test queued for live demo delivery.')
      else setNotice(platforms.some(platform => saved.destinations[platform].configured && saved.destinations[platform].enabled)
        ? 'Synthetic test queued.' : 'Dry run queued. No notifications will be sent.')
    })
  }

  function testConnection(platform: Platform) {
    if (publicDemo) {
      runTest(platform)
      return
    }
    void perform(async () => {
      const saved = await persist()
      await api.testConnection(saved.id!, platform)
      setWorkflow(await api.workflow(saved.id!))
      setNotice(`Test notification delivered to ${platform === 'discord' ? 'Discord' : 'Telegram'}.`)
    })
  }

  function remove(saved: Workflow) {
    if (!window.confirm(`Delete “${saved.name}”? Its execution history will remain available.`)) return
    void perform(async () => {
      await api.remove(saved.id!)
      if (saved.id === workflow.id) {
        setWorkflow(blank(preferences?.default_template || starterTemplate))
        setExecution(null); setDirty(false); setCreds({}); setSelected(null)
        sessionStorage.removeItem(sessionWorkflow)
      }
      await loadWorkspace()
      setNotice('Workflow deleted.')
    })
  }

  function signIn(event: FormEvent) {
    event.preventDefault()
    void perform(async () => {
      setToken(token)
      await loadWorkspace()
      setAuth(false)
      setTokenInput('')
    })
  }

  function resetDemo() {
    if (!window.confirm('Reset your demo workflow and clear its execution history?')) return
    void perform(async () => {
      const { workflow, settings } = await api.resetDemo()
      setPreferences(settings)
      setOpenRun(null)
      assign(workflow)
      setNotice('Demo workspace reset.')
    })
  }

  const title = routes.find(item => item.id === route)?.label
  useEffect(() => { document.title = `ytRelay — ${title}` }, [title])

  return <div className="app-shell">
    <aside className="rail" aria-label="Main navigation">
      <button className="brand-icon" aria-label="ytRelay home" title="ytRelay home" onClick={() => navigate('builder')}><Logo /></button>
      <div className="rail-divider" />
      <nav>{routes.slice(0, 4).map(({ id, label, icon: Icon }) => <button key={id} title={label} aria-label={label} aria-current={route === id ? 'page' : undefined}
        className={route === id ? 'rail-active' : ''} onClick={() => navigate(id)}><Icon size={21} /></button>)}</nav>
      <div className="rail-bottom"><button title="Settings" aria-label="Settings" aria-current={route === 'settings' ? 'page' : undefined} className={route === 'settings' ? 'rail-active' : ''} onClick={() => navigate('settings')}><Settings2 size={21} /></button>
        <button title="Integration setup" aria-label="Integration setup" onClick={() => navigate('integrations')}><CircleHelp size={20} /></button>
      </div>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <button className="wordmark" onClick={() => navigate('builder')}>yt<span>Relay</span></button>
        <div className="topbar-divider" /><span className="breadcrumb-root">Workspace</span><ChevronRight size={14} /><span className="breadcrumb-current">{title}</span>
        {publicDemo ? <div className="topbar-demo"><Badge status="configured">Public Demo</Badge></div>
          : <div className="topbar-tagline">Publish once. Notify everywhere.</div>}
      </header>
      {auth ? <main className="auth-screen"><form className="auth-form" onSubmit={signIn}>
        <div className="auth-icon"><LockKeyhole size={24} /></div><h1>Unlock your workspace</h1>
        <p>Enter the access token configured on your ytRelay server.</p>
        {error && <div role="alert" className="inline-error">{error}</div>}
        <Label htmlFor="access-token">Workspace access token</Label>
        <input id="access-token" type="password" autoComplete="off" autoFocus required value={token} onChange={event => setTokenInput(event.target.value)} />
        <Button variant="default" disabled={busy}>Open workspace <ArrowRight size={16} /></Button>
      </form></main> : !initialized && route !== 'builder' ? <div className="page">{error || 'Loading workspace…'}</div>
        : route === 'builder' ? <>
        <header className="workflow-header">
          <div className="workflow-identity"><div className="workflow-icon"><WorkflowIcon size={21} /></div><div>
            <div className="title-row"><input ref={titleInput} aria-label="Workflow name" className="workflow-title"
              style={{ width: `clamp(170px, ${Math.max(workflow.name.length, 17) * 0.58}em, 370px)` }}
              value={workflow.name} maxLength={100} disabled={busy || loading}
              onChange={event => { setWorkflow(previous => ({ ...previous, name: event.target.value })); setDirty(true) }} />
              <button className="edit-title" aria-label="Edit workflow name" title="Edit workflow name" onClick={() => { titleInput.current?.focus(); titleInput.current?.select() }}><Pencil size={13} /></button>
            </div>
            <div className="workflow-meta"><Badge status={workflow.active ? 'active' : workflow.id ? 'inactive' : 'draft'}>{workflow.active ? 'Active' : workflow.id ? 'Inactive' : 'Draft'}</Badge>
              <span>{dirty ? 'Unsaved changes' : workflow.id ? 'Saved to workspace' : 'New workflow'}</span></div>
          </div></div>
          <div className="header-actions">
            {!publicDemo && <Button title="New workflow" aria-label="New workflow" className="new-button" onClick={newWorkflow} disabled={busy || loading}><Plus size={17} /></Button>}
            <Button onClick={save} disabled={busy || loading || (!dirty && workflow.id !== null)}><Save size={16} /><span>Save workflow</span></Button>
            <Button variant={workflow.active ? 'outline' : 'default'} onClick={activate} disabled={busy || loading}>
              <Power size={16} />{publicDemo ? (workflow.active ? 'Stop monitoring' : 'Start monitoring') : (workflow.active ? 'Deactivate' : 'Activate')}</Button>
          </div>
        </header>
        <main className="builder">
          <Flow key={workflow.id ?? 'unsaved'} workflow={workflow} execution={execution} selected={selected} select={choose} setLayout={setLayout}
            busy={busy || loading} dirty={dirty} save={save} test={() => runTest()} openRun={setOpenRun} />
          <Inspector workflow={workflow} preferences={preferences} selected={selected} select={choose} credentials={creds}
            busy={busy || loading} error={error} resolve={resolve} clearChannel={clearChannel} updateTemplate={changeTemplate}
            updateCredentials={changeCredentials} toggle={setPlatform} test={testConnection} />
        </main>
      </> : route === 'workflows' ? <WorkflowsPage workflows={workspaceWorkflows} error={error} add={newWorkflow} edit={edit} remove={remove} busy={busy} publicDemo={publicDemo} />
        : route === 'history' ? <HistoryPage openRun={setOpenRun} refreshKey={refreshKey} />
        : route === 'integrations' ? <IntegrationsPage workflows={workspaceWorkflows} edit={edit} add={newWorkflow} preferences={preferences} />
        : publicDemo ? <Page title="Demo workspace" description={`Workspaces expire after ${preferences.session_ttl_minutes} minutes without edits or actions. Monitoring lasts up to ${preferences.session_ttl_minutes} minutes per activation.`}>
          {error && <div className="inline-error" role="alert">{error}</div>}
          <p>{preferences.live_delivery_enabled ? 'Live demo delivery uses a fixed announcement and is subject to quotas.' : 'Live demo delivery is off. Runs show a dry-run preview.'}</p>
          <Button onClick={resetDemo} disabled={busy}><RotateCcw size={16} />Reset Demo Workspace</Button>
        </Page>
        : preferences ? <SettingsPage preferences={preferences} busy={busy} error={error} save={values => void perform(async () => {
          setPreferences(await api.saveSettings(values)); setNotice('Settings saved.')
          if (workflow.id === null && !dirty) setWorkflow(blank(values.default_template))
        })} /> : <div className="page">{error || 'Loading workspace settings…'}</div>}
    </div>
    {!auth && (notice || (error && route === 'builder' && !selected)) && <div className={`toast ${error ? 'toast-error' : ''}`} role={error ? 'alert' : 'status'}>
      <span>{error || notice}</span><button aria-label="Dismiss message" onClick={() => { setNotice(''); setError('') }}><X size={16} /></button>
    </div>}
    {!auth && !initialized && loading && <div className="loading-indicator" role="status"><LoaderCircle size={15} className="animate-spin" /> Connecting to ytRelay…</div>}
    {openRun !== null && !auth && <RunDialog key={openRun} id={openRun} close={() => setOpenRun(null)} onRetry={() => {
      setRefreshKey(value => value + 1)
      if (execution?.id === openRun) void api.run(openRun).then(setExecution).catch((err: Error) => setError(err.message))
    }} />}
  </div>
}
