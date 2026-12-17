import { ArrowLeft, ArrowRight, Check, ChevronRight, ExternalLink, Eye, EyeOff, Info, Link2, Search, X, Zap } from 'lucide-react'
import { useRef, useState } from 'react'
import type { Credentials, NodeId, Platform, Preferences, Workflow } from './model'
import { dateLabel, demoThumbnail, demoVideo, isPlatform, nodeInfo, pipeline, variables } from './model'
import { Badge, Button, Label, Tile } from './ui'

const groups = ['Triggers', 'Processing', 'Actions']

type Props = {
  selected: NodeId | null; select: (node: NodeId | null) => void; workflow: Workflow; preferences: Preferences | null
  credentials: Partial<Record<Platform, Credentials & { clear?: boolean }>>
  busy: boolean; error: string; resolve: (value: string) => void; clearChannel: () => void
  updateTemplate: (value: string) => void; updateCredentials: (platform: Platform, values: Credentials & { clear?: boolean }) => void
  toggle: (platform: Platform, value: boolean) => void; test: (platform: Platform) => void
}

function Library({ select, preferences }: Pick<Props, 'select' | 'preferences'>) {
  const [search, setSearch] = useState('')
  const matching = pipeline.filter(key => Object.values(nodeInfo[key]).join(' ').toLowerCase().includes(search.trim().toLowerCase()))
  return <>
    <header className="inspector-header"><h2>Node library</h2><p>Select a node to configure your workflow.</p></header>
    <div className="library-search"><Search size={16} /><input aria-label="Search nodes" placeholder="Search nodes…" value={search} onChange={event => setSearch(event.target.value)} />
      {search && <button aria-label="Clear search" onClick={() => setSearch('')}><X size={14} /></button>}
    </div>
    <div className="library-groups">
      {groups.map(group => {
        const entries = matching.filter(key => nodeInfo[key].group === group)
        return entries.length > 0 && <section className="library-group" key={group}>
          <h3>{group}</h3>
          {entries.map(key => <button className="library-node" key={key} onClick={() => select(key)}>
            <Tile node={key} /><span className="library-node-text"><strong>{nodeInfo[key].short}</strong><span>{nodeInfo[key].library}</span></span><ChevronRight size={14} />
          </button>)}
        </section>
      })}
      {matching.length === 0 && <p className="library-empty">No nodes match “{search}”.</p>}
    </div>
    {!search && <div className="library-note"><span className="library-note-icon"><Zap size={16} /></span>
      <div><strong>Two ways to catch an upload</strong><p>WebSub pushes new events. RSS checks every {preferences?.poll_interval_minutes ?? 15} min as a fallback.</p></div>
    </div>}
  </>
}

function Preview({ template, channelName, platform }: { template: string; channelName: string | null; platform?: Platform }) {
  const [show, setShow] = useState(false)
  const values: Record<string, string> = {
    video_title: 'The Making of a Moment', channel_name: channelName || 'Studio North', video_url: demoVideo,
    thumbnail_url: demoThumbnail, published_date: new Date().toISOString().replace(/\.\d+Z$/, 'Z'),
  }
  const text = template.replace(/\{\{\s*([a-z_]+)\s*\}\}/g, (match, name: string) => values[name] ?? match)
  return <div className={`message-preview ${platform ? `preview-${platform}` : ''}`}>
    <div className="preview-caption"><span>Live preview</span><span>Sample upload</span></div>
    <strong>{values.video_title}</strong>
    <p>{text}</p>
    {platform && <button className="preview-image-toggle" onClick={() => setShow(!show)}>{show ? 'Hide thumbnail' : 'Show thumbnail'}</button>}
    {show && <img src={demoThumbnail} alt="Sample YouTube thumbnail" />}
    <a href={demoVideo} target="_blank" rel="noreferrer">Watch on YouTube <ExternalLink size={12} /></a>
  </div>
}

function SecretField({ id, label, value, placeholder, update }: {
  id: string; label: string; value: string; placeholder: string; update: (value: string) => void
}) {
  const [visible, setVisible] = useState(false)
  return <div className="field"><Label htmlFor={id}>{label}</Label><div className="secret-input">
    <input id={id} type={visible ? 'text' : 'password'} value={value} placeholder={placeholder} onChange={event => update(event.target.value)} autoComplete="off" spellCheck={false} />
    <button type="button" onClick={() => setVisible(!visible)} aria-label={visible ? `Hide ${label}` : `Show ${label}`}>{visible ? <EyeOff size={16} /> : <Eye size={16} />}</button>
  </div></div>
}

function ChannelForm({ workflow, resolve, busy, clearChannel, preferences }: Pick<Props, 'workflow' | 'resolve' | 'busy' | 'clearChannel' | 'preferences'>) {
  const [url, setUrl] = useState(workflow.channel_id || '')
  return <>
    <form className="inspector-form" onSubmit={event => { event.preventDefault(); resolve(url) }}>
      <div className="field">
        <Label htmlFor="channel">Channel URL or ID</Label>
        <input id="channel" value={url} onChange={event => setUrl(event.target.value)} disabled={workflow.active || busy} placeholder="youtube.com/channel/UC…" maxLength={300} />
        <p className="field-hint">{preferences?.handle_lookup ? 'You can also use a YouTube @handle URL.' : 'Use a channel ID beginning with UC or a /channel/ URL.'}</p>
      </div>
      <Button type="submit" disabled={!url.trim() || busy || workflow.active}><Link2 size={15} /> Resolve channel</Button>
    </form>
    {workflow.channel_id && <div className="info-box resolved-channel">
      <Check size={17} /><div><strong>{workflow.channel_name}</strong><small>{workflow.channel_id}</small></div>
      {!workflow.active && <button onClick={() => { clearChannel(); setUrl('') }} aria-label="Remove channel"><X size={15} /></button>}
    </div>}
    <div className="info-box"><Info size={17} /><div><strong>Subscription status</strong><Badge status={workflow.subscription.status} /></div></div>
    {workflow.active && <p className="field-hint">Deactivate this workflow to change its channel.</p>}
  </>
}

function TemplateForm({ workflow, updateTemplate, preferences }: Pick<Props, 'workflow' | 'updateTemplate' | 'preferences'>) {
  const editor = useRef<HTMLTextAreaElement>(null)
  function insert(name: string) {
    const input = editor.current
    if (!input) return
    const token = `{{${name}}}`
    const offset = input.selectionStart
    updateTemplate(workflow.template.slice(0, offset) + token + workflow.template.slice(input.selectionEnd))
    requestAnimationFrame(() => { input.focus(); input.setSelectionRange(offset + token.length, offset + token.length) })
  }
  return <>
    <div className="field"><Label htmlFor="template">Announcement template</Label>
      <textarea id="template" ref={editor} value={workflow.template} onChange={event => updateTemplate(event.target.value)} rows={6} maxLength={4000} />
    </div>
    <div className="tokens" aria-label="Template variables">
      {variables.map(variable => <button key={variable} type="button" title={`Insert ${variable}`} onClick={() => insert(variable)}>{`{{${variable}}}`}</button>)}
    </div>
    {preferences?.public_demo && <p className="field-hint">Your template applies to previews and dry runs. Live demo notifications use a fixed announcement.</p>}
    <Preview template={workflow.template} channelName={workflow.channel_name} />
  </>
}

function DestinationForm({ platform, workflow, credentials, busy, updateCredentials, toggle, test, select, preferences }: Props & { platform: Platform }) {
  const dest = workflow.destinations[platform]
  const changes = credentials[platform] || {}
  const publicDemo = preferences?.public_demo
  const stored = (publicDemo ? dest.personal : dest.configured) && !changes.clear
  const configured = changes.clear ? Boolean(dest.preconfigured) : dest.configured
  const entered = changes.webhook_url || changes.bot_token || changes.chat_id
  const update = (values: Credentials) => updateCredentials(platform, { ...changes, ...values, clear: false })
  return <>
    <label className="switch-field"><span><strong>Send to {nodeInfo[platform].title}</strong><small>Include this destination in your workflow.</small></span>
      <input type="checkbox" role="switch" checked={dest.enabled} onChange={event => toggle(platform, event.target.checked)} /><span className="switch-track" />
    </label>
    {publicDemo && <div className="info-box"><Info size={16} /><div>
      <Badge status={configured ? 'configured' : 'inactive'}>{stored ? 'Your credentials are saved' : dest.preconfigured ? 'Preconfigured demo destination' : 'No credentials saved'}</Badge>
      <p>Credentials are saved only in your demo workspace. {preferences.live_delivery_enabled ? 'Choose Test connection to send a test to this destination.' : 'Live delivery is off. Tests run in dry-run mode.'}</p>
    </div></div>}
    {platform === 'discord' ? <>
      <SecretField id="webhook" label="Webhook URL" value={changes.webhook_url || ''} placeholder={stored ? '••••••••••••••••' : 'https://discord.com/api/webhooks/…'} update={webhook_url => update({ webhook_url })} />
      <p className="field-hint">In Discord, open your channel’s Edit Channel → Integrations → Webhooks and copy the webhook URL.</p>
    </> : <>
      <SecretField id="bot-token" label="Bot token" value={changes.bot_token || ''} placeholder={stored ? '••••••••••••••••' : 'Token from BotFather'} update={bot_token => update({ bot_token })} />
      <SecretField id="chat-id" label="Chat ID" value={changes.chat_id || ''} placeholder={stored ? '••••••••••••••••' : '@channelname or -100…'} update={chat_id => update({ chat_id })} />
      <p className="field-hint">Use <a href="https://t.me/BotFather" target="_blank" rel="noreferrer">@BotFather</a> and /newbot. Add the bot to your channel as an admin with permission to post messages.</p>
    </>}
    <div className="connection-actions">
      <Button onClick={() => test(platform)} disabled={busy || (publicDemo && !dest.enabled) || !(configured || entered)}><Zap size={15} /> Test connection</Button>
      {stored && <Button variant="ghost" onClick={() => updateCredentials(platform, { clear: true })}>
        {publicDemo ? (dest.preconfigured ? 'Use demo destination' : 'Remove credentials') : 'Disconnect'}</Button>}
    </div>
    {changes.clear && <p className="field-hint">Save the workflow to remove your saved credentials.</p>}
    {dest.tested_at && configured && !changes.clear && !entered && <p className="field-hint success-text">Test confirmed {dateLabel(dest.tested_at)}</p>}
    <Preview template={workflow.template} channelName={workflow.channel_name} platform={platform} />
    <Button variant="ghost" onClick={() => select('formatter')}>Edit announcement <ArrowRight size={14} /></Button>
  </>
}

export default function Inspector(props: Props) {
  const { selected, select, workflow, busy, error, preferences } = props
  return <aside className="inspector" aria-label={selected ? 'Node configuration' : 'Node library'}>
    {!selected ? <Library select={select} preferences={preferences} /> : <>
      <div className="inspector-back"><button onClick={() => select(null)}><ArrowLeft size={15} /> Node library</button><button aria-label="Close configuration" onClick={() => select(null)}><X size={17} /></button></div>
      <div className="config-heading"><Tile node={selected} large /><div><h2>{nodeInfo[selected].title}</h2><p>{nodeInfo[selected].description}</p></div></div>
      {error && <div className="inline-error" role="alert">{error}</div>}
      <fieldset className="config-content" disabled={busy}>
        {selected === 'youtube' && <ChannelForm {...props} key={workflow.id} />}
        {selected === 'formatter' && <TemplateForm {...props} />}
        {isPlatform(selected) && <DestinationForm {...props} key={selected} platform={selected} />}
        {selected === 'websub' && <>
          <div className="info-box"><Info size={17} /><div><strong>Google WebSub</strong><Badge status={workflow.subscription.status} /></div></div>
          {workflow.monitoring_until && <p className="field-hint">Demo monitoring ends {dateLabel(workflow.monitoring_until)}.</p>}
          {workflow.subscription.expires_at && <p className="field-hint">Google lease expires {dateLabel(workflow.subscription.expires_at)}.</p>}
          {workflow.subscription.error && <div className="inline-error">{workflow.subscription.error}</div>}
          <p className="field-hint">{preferences?.websub_available ? 'Google verifies the callback after activation. RSS also checks for missed uploads.'
            : preferences?.public_demo ? 'Monitoring requires a deployed HTTPS callback. You can still run a synthetic test.'
            : 'Set PUBLIC_BASE_URL to your backend HTTPS address to receive push events.'}</p>
        </>}
        {selected === 'filter' && <div className="info-box">
          <Info size={17} /><div><strong>Always enabled</strong><p>Each video runs once per workflow. The filter skips uploads present at activation and updates to videos already seen.</p></div>
        </div>}
      </fieldset>
    </>}
  </aside>
}
