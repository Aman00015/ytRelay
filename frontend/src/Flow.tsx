import {
  Background, BackgroundVariant, getViewportForBounds, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider,
  useReactFlow, useStore,
} from '@xyflow/react'
import type { Dimensions, Edge, Node, NodeChange, NodeProps, Viewport } from '@xyflow/react'
import { Check, CircleAlert, Clock3, Focus, LoaderCircle, Minus, Play, Plus, RotateCcw, Save, Workflow as WorkflowIcon } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import type { Execution, Layout, NodeId, Workflow } from './model'
import { defaultLayout, isPlatform, nodeInfo, pipeline, dateLabel, statusLabel, isPending } from './model'
import { Badge, Button, Tile } from './ui'

type FlowData = { node: NodeId; activity: string; text: string; disabled: boolean }
type PipelineNode = Node<FlowData, 'pipeline'>
const links: [NodeId, NodeId][] = [
  ['youtube', 'websub'], ['websub', 'filter'], ['filter', 'formatter'], ['formatter', 'discord'], ['formatter', 'telegram'],
]
const fitOptions = { padding: 0.07, minZoom: 0.35, maxZoom: 1.02 }

function PipelineCard({ data, selected }: NodeProps<PipelineNode>) {
  const { node, activity, text, disabled } = data
  const { title, description } = nodeInfo[node]
  const sending = activity === 'processing' || activity === 'sending'
  const complete = activity === 'complete' || activity === 'delivered'
  const error = activity === 'failed' || activity === 'uncertain'
  return (
    <div className={`flow-node tone-${node} ${selected ? 'node-selected' : ''} ${disabled ? 'node-disabled' : ''} ${sending ? 'node-processing' : ''}`}>
      {node !== 'youtube' && <Handle type="target" position={Position.Left} />}
      <div className="flow-node-top">
        <Tile node={node} large />
        <span className={`node-state node-state-${activity}`} title={text} aria-label={text}>
          {sending ? <LoaderCircle size={14} className="animate-spin" /> : complete ? <Check size={13} /> :
            error ? <CircleAlert size={13} /> : <span className="status-dot" />}
        </span>
      </div>
      <div className="flow-node-title">{title}</div>
      <div className="flow-node-description">{description}</div>
      <span className={`flow-node-status node-state-${activity}`}>{text}</span>
      {!isPlatform(node) && <Handle type="source" position={Position.Right} />}
    </div>
  )
}

const nodeTypes = { pipeline: PipelineCard }
const executionStep: Record<NodeId, string> = { youtube: 'trigger', websub: 'websub', filter: 'filter', formatter: 'formatter', discord: 'discord', telegram: 'telegram' }

function configuration(node: NodeId, workflow: Workflow): FlowData {
  if (isPlatform(node)) {
    const { configured, enabled } = workflow.destinations[node]
    return { node, disabled: !enabled, activity: configured && enabled ? 'ready' : 'unset',
      text: enabled ? (configured ? 'Configured' : 'Needs setup') : 'Disabled' }
  }
  if (node === 'youtube') return { node, disabled: false, activity: workflow.channel_id ? 'ready' : 'unset', text: workflow.channel_id ? 'Channel set' : 'Needs setup' }
  if (node === 'websub') {
    const status = workflow.subscription.status
    return { node, disabled: false, activity: status === 'subscribed' ? 'ready' : status === 'error' ? 'failed' : 'unset',
      text: status === 'inactive' ? 'Standby' : statusLabel[status] || status }
  }
  return { node, disabled: false, activity: 'ready', text: 'Ready' }
}

function nodeData(node: NodeId, workflow: Workflow, execution: Execution | null): FlowData {
  const base = configuration(node, workflow)
  if (!execution) return base
  const step = executionStep[node]
  if (isPlatform(node)) {
    const state = execution.deliveries[node]?.status
    if (state) return { ...base, activity: state, text: statusLabel[state] || state }
    if (execution.status === 'dry_run') return { ...base, activity: 'skipped', text: 'Dry run' }
    return base
  }
  if (isPending(execution.status) && execution.current_step === step) {
    return { ...base, activity: 'processing', text: 'Processing' }
  }
  const state = execution.steps[step]?.status
  return state ? { ...base, activity: state, text: statusLabel[state] || state } : base
}

type Props = {
  workflow: Workflow; selected: NodeId | null; execution: Execution | null; busy: boolean; dirty: boolean
  select: (node: NodeId | null) => void; setLayout: (layout: Layout) => void; save: () => void; test: () => void
  openRun: (id: number) => void
}

function EditorCanvas({ workflow, selected, execution, busy, dirty, select, setLayout, save, test, openRun }: Props) {
  const flow = useReactFlow<PipelineNode>()
  const percent = useStore(state => Math.round(state.transform[2] * 100))
  const canvasWidth = useStore(state => state.width)
  const canvasHeight = useStore(state => state.height)
  const [nodeDimensions, setNodeDimensions] = useState<Partial<Record<NodeId, Dimensions>>>({})
  const nodes: PipelineNode[] = pipeline.map(id => ({
    id, type: 'pipeline', position: workflow.layout[id] ?? defaultLayout[id], data: nodeData(id, workflow, execution),
    selected: id === selected, ariaLabel: nodeInfo[id].title, measured: nodeDimensions[id],
  }))
  const edges: Edge[] = links.map(([source, target]) => {
    const targetState = nodes.find(node => node.id === target)!.data.activity
    const processing = targetState === 'processing' || targetState === 'sending'
    const completed = targetState === 'complete' || targetState === 'delivered'
    const disabled = isPlatform(target) && !workflow.destinations[target].enabled
    const color = processing ? '#e36a51' : completed ? '#74927a' : disabled ? '#c9cfca' : '#99a49e'
    return { id: `${source}-${target}`, source, target, type: 'default', animated: processing, selectable: false,
      style: { stroke: color, strokeWidth: processing ? 2 : 1.5, strokeDasharray: disabled ? '4 4' : undefined },
      markerEnd: { type: MarkerType.ArrowClosed, color, width: 14, height: 14 },
    }
  })
  const onNodesChange = useCallback((changes: NodeChange<PipelineNode>[]) => {
    const positions: Layout = {}
    const measurements: Partial<Record<NodeId, Dimensions>> = {}
    for (const change of changes) {
      if (change.type === 'position' && change.position) positions[change.id as NodeId] = change.position
      if (change.type === 'select' && change.selected) select(change.id as NodeId)
      if (change.type === 'dimensions' && change.dimensions) measurements[change.id as NodeId] = change.dimensions
    }
    if (Object.keys(positions).length) setLayout({ ...workflow.layout, ...positions })
    // Controlled nodes retain their measurements when execution status changes their data.
    if (Object.keys(measurements).length) setNodeDimensions(previous => ({ ...previous, ...measurements }))
  }, [select, setLayout, workflow.layout])

  const keepWorkflowInView = useCallback((viewport: Viewport) => {
    if (!flow.viewportInitialized || !canvasWidth || !canvasHeight) return
    const cards = pipeline.map(id => flow.getNodesBounds([id])).filter(card => card.width && card.height)
    if (!cards.length) return

    function hasVisibleCard({ x, y, zoom }: Viewport) {
      return cards.some(card => {
        const left = x + card.x * zoom
        const top = y + card.y * zoom
        const visibleWidth = Math.min(left + card.width * zoom, canvasWidth) - Math.max(left, 0)
        const visibleHeight = Math.min(top + card.height * zoom, canvasHeight) - Math.max(top, 0)
        return visibleWidth >= 12 && visibleHeight >= 12
      })
    }

    if (hasVisibleCard(viewport)) return
    const { minZoom, maxZoom, padding } = fitOptions
    const fitted = getViewportForBounds(flow.getNodesBounds(pipeline), canvasWidth, canvasHeight, minZoom, maxZoom, padding)
    if (hasVisibleCard(fitted)) void flow.setViewport(fitted, { duration: 240 })
    else void flow.fitView({ ...fitOptions, nodes: [{ id: 'youtube' }], duration: 240 })
  }, [canvasHeight, canvasWidth, flow])

  useEffect(() => {
    keepWorkflowInView(flow.getViewport())
  }, [flow, keepWorkflowInView])

  function fit() { void flow.fitView({ ...fitOptions, duration: 240 }) }
  function reset() {
    setLayout({})
    requestAnimationFrame(() => requestAnimationFrame(fit))
  }

  return (
    <section className="canvas" aria-label="Workflow canvas">
      <ReactFlow<PipelineNode>
        nodes={nodes} edges={edges} nodeTypes={nodeTypes} onNodesChange={onNodesChange}
        nodesConnectable={false} nodesDraggable={!busy} edgesReconnectable={false} deleteKeyCode={null}
        onNodeClick={(_event, node) => select(node.id as NodeId)} onPaneClick={() => select(null)}
        onMoveEnd={(_event, viewport) => keepWorkflowInView(viewport)}
        minZoom={0.35} maxZoom={1.6} fitView fitViewOptions={fitOptions}
        proOptions={{ hideAttribution: false }}
      >
        <Background variant={BackgroundVariant.Dots} gap={19} size={1.13} color="#cfd5cd" />
      </ReactFlow>
      <div className="canvas-heading">
        <div className="canvas-heading-icon"><WorkflowIcon size={18} /></div>
        <div><h2>Workflow canvas</h2><p>Drag nodes to arrange your pipeline.</p></div>
      </div>
      <div className="canvas-tools">
        <div className="canvas-actions">
          <Button variant="default" onClick={test} disabled={busy || isPending(execution?.status)}>
            {isPending(execution?.status) ? <LoaderCircle size={15} className="animate-spin" /> : <Play size={15} />} Run test
          </Button>
          <Button className="canvas-save" onClick={save} disabled={busy || (!dirty && workflow.id !== null)} aria-label="Save workflow from canvas">
            <Save size={15} /><span>Save</span>
          </Button>
        </div>
        <div className="viewport-tools" role="group" aria-label="Canvas controls">
          <button onClick={reset} disabled={busy} title="Reset layout" aria-label="Reset layout"><RotateCcw size={16} /></button>
          <button onClick={fit} title="Fit view" aria-label="Fit view"><Focus size={17} /></button>
          <span className="tool-divider" />
          <button onClick={() => void flow.zoomOut({ duration: 180 })} title="Zoom out" aria-label="Zoom out"><Minus size={16} /></button>
          <span className="zoom-value">{percent}%</span>
          <button onClick={() => void flow.zoomIn({ duration: 180 })} title="Zoom in" aria-label="Zoom in"><Plus size={16} /></button>
        </div>
      </div>
      <footer className="canvas-footer">
        <div><span className={`footer-dot ${workflow.subscription.status === 'subscribed' ? 'footer-live' : ''}`} /> WebSub <span className="footer-separator" /> <strong>{statusLabel[workflow.subscription.status] || workflow.subscription.status}</strong></div>
        {execution ? <button onClick={() => openRun(execution.id)} title={dateLabel(execution.created_at)}>
          <Clock3 size={14} /> <span>Last run</span> <Badge status={execution.status} />
        </button> : <div><Clock3 size={14} /><span>Last run</span><strong>{dateLabel(workflow.last_execution?.created_at)}</strong></div>}
      </footer>
    </section>
  )
}

export default function Flow(props: Props) {
  return <ReactFlowProvider><EditorCanvas {...props} /></ReactFlowProvider>
}
