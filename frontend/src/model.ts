export type Platform = 'discord' | 'telegram'
export type NodeId = 'youtube' | 'websub' | 'filter' | 'formatter' | Platform
export type Position = { x: number; y: number }
export type Layout = Partial<Record<NodeId, Position>>
export type Credentials = { webhook_url?: string; bot_token?: string; chat_id?: string }
export type Destination = { enabled: boolean; configured: boolean; tested_at: string | null; personal?: boolean; preconfigured?: boolean }
export type Subscription = { status: string; expires_at: string | null; error: string | null }
export type RunSummary = { id: number; status: string; created_at: string }
export type Workflow = {
  id: number | null; name: string; channel_id: string | null; channel_name: string | null
  template: string; active: boolean; layout: Layout; subscription: Subscription
  monitoring_until?: string | null
  destinations: Record<Platform, Destination>; last_execution: RunSummary | null
}
export type WorkflowInput = Pick<Workflow, 'name' | 'channel_id' | 'template' | 'layout'> & {
  destinations: Record<Platform, Credentials & { enabled: boolean; clear?: boolean }>
}
export type Delivery = {
  status: string; attempts: { at: string; status: string; error: string | null; http_status: number | null }[]
  retry_count: number; error: string | null; next_attempt_at: string
}
export type Execution = RunSummary & {
  workflow_id: number | null; workflow_name: string; title: string; video_id: string
  video_url: string; thumbnail_url: string; channel_name: string; published_at: string
  source: 'test' | 'websub' | 'rss'; synthetic: boolean; current_step: string; message: string | null
  steps: Record<string, { status: string; at: string }>; finished_at: string | null
  deliveries: Partial<Record<Platform, Delivery>>
  demo_delivery?: { mode: 'dry_run' | 'live'; reason: string | null } | null
}
export type Preferences = {
  poll_interval_minutes: number; default_template: string; last_poll_at: string | null
  websub_available: boolean; handle_lookup: boolean
  public_demo?: boolean; live_delivery_enabled?: boolean; session_ttl_minutes?: number
}
export type ResolvedChannel = { channel_id: string; channel_name: string; recent_uploads: number }

export const platforms: Platform[] = ['discord', 'telegram']
export const pipeline: NodeId[] = ['youtube', 'websub', 'filter', 'formatter', ...platforms]
export const defaultLayout: Record<NodeId, Position> = {
  youtube: { x: 0, y: 112 }, websub: { x: 173, y: 112 }, filter: { x: 346, y: 112 },
  formatter: { x: 519, y: 112 }, discord: { x: 711, y: 20 }, telegram: { x: 711, y: 204 },
}

export const nodeInfo = {
  youtube: { title: 'YouTube Trigger', short: 'YouTube', description: 'New video published', library: 'Watch for new uploads', group: 'Triggers' },
  websub: { title: 'WebSub Event', short: 'WebSub', description: 'Receive push event', library: 'Receive upload events', group: 'Processing' },
  filter: { title: 'Duplicate Filter', short: 'Deduplicate', description: 'Skip duplicate events', library: 'Block repeat notifications', group: 'Processing' },
  formatter: { title: 'Message Formatter', short: 'Formatter', description: 'Build announcement', library: 'Personalize your message', group: 'Processing' },
  discord: { title: 'Discord', short: 'Discord', description: 'Send a channel embed', library: 'Post a rich message', group: 'Actions' },
  telegram: { title: 'Telegram', short: 'Telegram', description: 'Send a channel post', library: 'Send a photo and caption', group: 'Actions' },
} satisfies Record<NodeId, { title: string; short: string; description: string; library: string; group: string }>

export const demoVideo = 'https://www.youtube.com/watch?v=aqz-KE-bpKQ'
export const demoThumbnail = 'https://i.ytimg.com/vi/aqz-KE-bpKQ/hqdefault.jpg'
export const variables = ['video_title', 'channel_name', 'video_url', 'thumbnail_url', 'published_date']
export const statusLabel: Record<string, string> = {
  dry_run: 'Dry run', queued: 'Queued', running: 'Running', sending: 'Sending', retrying: 'Retry scheduled',
  delivered: 'Delivered', partial: 'Partially delivered', uncertain: 'Unconfirmed', failed: 'Failed',
  cancelled: 'Cancelled', inactive: 'Inactive', pending: 'Awaiting verification', polling: 'RSS fallback',
  renewing: 'Renewing', subscribed: 'Subscribed', error: 'Hub error', unsubscribing: 'Unsubscribing',
  unsubscribed: 'Unsubscribed', complete: 'Complete', skipped: 'Skipped',
}
export const sourceLabel = { websub: 'WebSub', rss: 'RSS', test: 'Test' }
export const stepLabel: Record<string, string> = {
  trigger: 'Upload event', websub: 'WebSub event', filter: 'Duplicate filter', formatter: 'Message formatter',
}

export function isPlatform(node: NodeId): node is Platform {
  return node === 'discord' || node === 'telegram'
}

export function isPending(status?: string) {
  return status === 'queued' || status === 'running'
}

export function dateLabel(value?: string | null) {
  return value ? new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value)) : '—'
}

export function normalize(workflow: Omit<Workflow, 'destinations'> & { destinations?: Partial<Record<Platform, Destination>> }): Workflow {
  const empty: Destination = { enabled: true, configured: false, tested_at: null }
  return { ...workflow, destinations: { discord: { ...empty }, telegram: { ...empty }, ...workflow.destinations } }
}

export function blank(template: string): Workflow {
  return normalize({
    id: null, name: 'Untitled workflow', channel_id: null, channel_name: null, template,
    active: false, layout: {}, last_execution: null, subscription: { status: 'inactive', expires_at: null, error: null },
  })
}
