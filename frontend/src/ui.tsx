import { Slot } from '@radix-ui/react-slot'
import { cva } from 'class-variance-authority'
import { clsx } from 'clsx'
import { Filter, Radio, TextCursorInput, Workflow as WorkflowIcon } from 'lucide-react'
import type { ComponentProps, ReactNode } from 'react'
import { twMerge } from 'tailwind-merge'
import type { NodeId } from './model'
import { statusLabel } from './model'

const buttonVariants = cva('button', {
  variants: { variant: { default: 'button-primary', outline: 'button-outline', ghost: 'button-ghost', danger: 'button-danger' } },
  defaultVariants: { variant: 'outline' },
})

export function Button({ asChild, variant, className, ...props }: ComponentProps<'button'> & {
  asChild?: boolean; variant?: 'default' | 'outline' | 'ghost' | 'danger'
}) {
  const Component = asChild ? Slot : 'button'
  return <Component className={twMerge(clsx(buttonVariants({ variant }), className))} {...props} />
}

export function Label({ children, htmlFor }: { children: ReactNode; htmlFor: string }) {
  return <label className="field-label" htmlFor={htmlFor}>{children}</label>
}

export function Badge({ status, children }: { status: string; children?: ReactNode }) {
  return <span className={`badge badge-${status}`}><span className="status-dot" />{children || statusLabel[status] || status}</span>
}

export function Logo({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M13.5 3.5 5 13h6l-.5 7.5L19 11h-6l.5-7.5Z" fill="currentColor" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
    </svg>
  )
}

export function NodeIcon({ node, size = 19 }: { node: NodeId; size?: number }) {
  if (node === 'websub') return <Radio size={size} />
  if (node === 'filter') return <Filter size={size} />
  if (node === 'formatter') return <TextCursorInput size={size} />
  if (node === 'youtube') return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M23.5 6.2a3 3 0 0 0-2.1-2.1C19.5 3.6 12 3.6 12 3.6s-7.5 0-9.4.5A3 3 0 0 0 .5 6.2C0 8.1 0 12 0 12s0 3.9.5 5.8a3 3 0 0 0 2.1 2.1c1.9.5 9.4.5 9.4.5s7.5 0 9.4-.5a3 3 0 0 0 2.1-2.1c.5-1.9.5-5.8.5-5.8s0-3.9-.5-5.8ZM9.6 15.6V8.4l6.2 3.6-6.2 3.6Z" />
    </svg>
  )
  if (node === 'telegram') return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M22.6 3.8a1 1 0 0 0-1-.1L2 11.3c-1.4.6-1.4 1.4-.2 1.8l5 1.6 1.9 5.8c.2.6.4.8.8.8.3 0 .7-.2 1-.5l2.7-2.6 5.7 4.2c1 .6 1.7.3 2-1l3-16.3c.1-.6-.1-1.1-.4-1.3ZM9 17.8l.4-3.8 10.3-9.1c.4-.4-.1-.5-.6-.2L7.9 12l-4.3-1.3 17-6.5-1.7 14.9-5.6-4.1c-.3-.2-.6-.2-.8.1L9 17.8Z" />
    </svg>
  )
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M20.3 4.4a19 19 0 0 0-4.8-1.5l-.6 1.2a18 18 0 0 0-5.8 0l-.6-1.2a19 19 0 0 0-4.8 1.5C.7 9 .1 13.4.4 17.8a20 20 0 0 0 5.9 3l1.3-2.1a12 12 0 0 1-1.9-1l.5-.4c3.7 1.8 7.8 1.8 11.6 0l.5.4a12 12 0 0 1-1.9 1l1.3 2.1a20 20 0 0 0 5.9-3c.4-5.1-.6-9.5-3.3-13.4ZM8.2 15.2c-1 0-1.8-.9-1.8-2.1s.8-2.1 1.8-2.1 1.8.9 1.8 2.1-.8 2.1-1.8 2.1Zm7.6 0c-1 0-1.8-.9-1.8-2.1s.8-2.1 1.8-2.1 1.8.9 1.8 2.1-.8 2.1-1.8 2.1Z" />
    </svg>
  )
}

export function Tile({ node, large = false }: { node: NodeId; large?: boolean }) {
  return <span className={`node-tile tone-${node}${large ? ' tile-large' : ''}`}><NodeIcon node={node} size={large ? 23 : 17} /></span>
}

export function Empty({ title, children, action }: { title: string; children: ReactNode; action?: ReactNode }) {
  return <div className="empty"><span className="empty-icon"><WorkflowIcon size={24} /></span><h2>{title}</h2><p>{children}</p>{action}</div>
}
