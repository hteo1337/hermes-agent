import type { CSSProperties, Ref } from 'react'

import { Clipboard, Eye, X } from '@/lib/icons'
import type { PetCompanion, PetCompanionCard, PetCompanionSection } from '@/store/pet-companion'

export interface PetCompanionPanelProps {
  companion: PetCompanion
  /** Mirrored snapshot went quiet (native overlay only). Close and Hide stay available. */
  stale: boolean
  /** Names hidden locally, ahead of any fresh snapshot. */
  redact: boolean
  onClose: () => void
  onNames: (show: boolean) => void
  onOpen: (target: string, scope: string) => void
  onReview: (target: string, scope: string, revision: number) => void
  onWatch: (on: boolean) => void
  panelRef?: Ref<HTMLDivElement>
  /** Cap when the host knows how much room it really has (in-window); defaults to the window height. */
  maxHeight?: number
}

const muted: CSSProperties = { color: 'var(--ui-text-secondary)', fontSize: 10 }

const button: CSSProperties = {
  background: 'transparent',
  border: '1px solid var(--ui-stroke-secondary)',
  borderRadius: 6,
  color: 'var(--foreground)',
  cursor: 'pointer',
  fontFamily: 'inherit',
  fontSize: 10,
  padding: '2px 6px'
}

// Local redaction must not need the publisher: a card id ends in the session's neutral ordinal.
const genericLabel = (card: PetCompanionCard) => `Session ${card.id.split('-').at(-1)}`

function Card({
  card,
  companion,
  redact,
  stale,
  onOpen,
  onReview
}: { card: PetCompanionCard } & Pick<
  PetCompanionPanelProps,
  'companion' | 'onOpen' | 'onReview' | 'redact' | 'stale'
>) {
  const names = companion.names && !redact
  const tasks = card.tasks

  return (
    <li
      data-slot="pet-companion-card"
      style={{ borderTop: '1px solid var(--ui-stroke-secondary)', display: 'grid', gap: 2, padding: '5px 0' }}
    >
      <span style={{ fontWeight: 600 }}>{names ? card.label : genericLabel(card)}</span>
      <span
        style={{
          color: card.tone === 'wait' ? 'var(--ui-yellow)' : card.tone === 'error' ? 'var(--ui-red)' : undefined
        }}
      >
        {card.phase}
      </span>
      {tasks && (
        <span style={muted}>
          {tasks.done}/{tasks.total} tasks done
          {tasks.unfinished ? ` · ${tasks.unfinished} unfinished` : ''} ·{' '}
          {tasks.source === 'live' ? 'live list' : 'last known list'}
        </span>
      )}
      {names && tasks && tasks.items.length > 0 && (
        <ul style={{ ...muted, listStyle: 'none', margin: 0, padding: 0 }}>
          {tasks.items.map((item, index) => (
            // Stateless rows; distinct tasks can sanitize to the same label, so the position is the key.
            <li key={index} style={{ overflowWrap: 'anywhere' }}>
              {item.active ? '▸ ' : '○ '}
              {item.label}
            </li>
          ))}
          {tasks.moreItems > 0 && <li>+{tasks.moreItems} more unfinished</li>}
        </ul>
      )}
      <span style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
        <button
          disabled={stale || !card.target}
          onClick={() => card.target && onOpen(card.target, companion.scope)}
          style={button}
          type="button"
        >
          Open session
        </button>
        {card.review && card.target && (
          <button
            disabled={stale}
            onClick={() => card.review && card.target && onReview(card.target, companion.scope, card.review.revision)}
            style={button}
            title="Sends a message to this session, asking its agent to review the unfinished tasks"
            type="button"
          >
            Ask agent to review
          </button>
        )}
      </span>
    </li>
  )
}

function Section({
  title,
  note,
  section,
  ...rest
}: { title: string; note?: string; section: PetCompanionSection } & Pick<
  PetCompanionPanelProps,
  'companion' | 'onOpen' | 'onReview' | 'redact' | 'stale'
>) {
  if (!section.cards.length) {
    return null
  }

  return (
    <section aria-label={title} style={{ display: 'grid', gap: 1 }}>
      <h3 style={{ fontSize: 10, fontWeight: 700, letterSpacing: 0.4, margin: '4px 0 0', textTransform: 'uppercase' }}>
        {title} ({section.total})
      </h3>
      {note && <span style={muted}>{note}</span>}
      <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
        {section.cards.map(card => (
          <Card card={card} key={card.id} {...rest} />
        ))}
      </ul>
      {section.hidden > 0 && <span style={muted}>+{section.hidden} more not shown — open Hermes to see all</span>}
    </section>
  )
}

/** Shared by the in-window pet and the native overlay: one component, two transports. */
export function PetCompanionPanel({
  companion,
  stale,
  redact,
  onClose,
  onNames,
  onOpen,
  onReview,
  onWatch,
  panelRef,
  maxHeight
}: PetCompanionPanelProps) {
  const names = companion.names && !redact
  const { context } = companion
  const where = [context.connection, names ? context.profile : null].filter(Boolean).join(' · ')
  const empty = !companion.needs.total && !companion.work.total && !companion.recent.total
  const rest = { companion, onOpen, onReview, redact, stale }

  return (
    <div
      aria-label="Work panel"
      data-slot="pet-companion"
      onKeyDown={event => {
        event.stopPropagation()

        if (event.key === 'Escape') {
          event.preventDefault()
          onClose()
        }
      }}
      onKeyUp={event => event.stopPropagation()}
      onPointerDown={event => event.stopPropagation()}
      onPointerMove={event => event.stopPropagation()}
      onPointerUp={event => event.stopPropagation()}
      ref={panelRef}
      role="region"
      style={{
        background: 'var(--ui-bg-elevated)',
        border: '1px solid var(--ui-stroke-secondary)',
        borderRadius: 10,
        boxShadow: 'var(--shadow-nous)',
        color: 'var(--foreground)',
        cursor: 'default',
        display: 'grid',
        fontSize: 11,
        gap: 4,
        lineHeight: 1.3,
        maxHeight: maxHeight ?? 'min(380px, calc(100vh - 16px))',
        minHeight: 0,
        overflowWrap: 'anywhere',
        overflowY: 'auto',
        padding: 8,
        pointerEvents: 'auto',
        textAlign: 'left',
        width: 'min(304px, calc(100vw - 16px))'
      }}
      tabIndex={-1}
    >
      <header style={{ alignItems: 'center', display: 'flex', gap: 4, justifyContent: 'space-between' }}>
        <strong>Work</strong>
        <span style={{ display: 'flex', gap: 4 }}>
          {/* Hide is local and instant. Reveal waits for a fresh scoped snapshot. */}
          <button
            aria-pressed={names}
            disabled={!names && stale}
            onClick={() => onNames(!names)}
            style={button}
            title={names ? 'Hide session and task names' : 'Show session and task names'}
            type="button"
          >
            {names ? 'Hide names' : 'Show names'}
          </button>
          <button
            aria-label="Close work panel"
            onClick={onClose}
            style={{ ...button, alignItems: 'center', display: 'inline-flex', padding: 2 }}
            type="button"
          >
            <X aria-hidden style={{ height: 12, width: 12 }} />
          </button>
        </span>
      </header>
      <span style={muted}>
        {where} ·{' '}
        {context.state === 'open' ? 'connected' : context.state === 'connecting' ? 'connecting…' : 'disconnected'}
      </span>
      {stale && (
        <span role="status" style={{ color: 'var(--ui-yellow)' }}>
          Status may be out of date. Actions are paused until Hermes updates this panel.
        </span>
      )}
      {context.state !== 'open' && (
        <span style={muted}>
          {context.state === 'connecting' ? 'Connecting…' : 'Disconnected — open Hermes to reconnect'}
        </span>
      )}
      <label style={{ ...muted, alignItems: 'center', display: 'flex', gap: 4 }}>
        <input
          checked={companion.watching}
          disabled={stale}
          onChange={event => onWatch(event.target.checked)}
          type="checkbox"
        />
        <Eye aria-hidden style={{ height: 11, width: 11 }} />
        Watch — read-only, no model calls, ends in 4 h
      </label>
      {companion.notice && (
        <span
          role="status"
          style={{ color: companion.notice.tone === 'error' ? 'var(--ui-red)' : 'var(--foreground)' }}
        >
          {companion.notice.text}
        </span>
      )}
      <Section
        note="Answer these in the session itself. Approvals are never available here."
        section={companion.needs}
        title="Needs you"
        {...rest}
      />
      <Section section={companion.work} title="Tasks / Work" {...rest} />
      <Section section={companion.recent} title="Recent outcomes" {...rest} />
      {empty && context.state === 'open' && <span style={muted}>Nothing needs you right now.</span>}
    </div>
  )
}

export interface PetWorkButtonProps {
  companion: PetCompanion
  open: boolean
  onToggle: () => void
  style?: CSSProperties
}

/** The explicit Work/Tasks control beside the pet. Never closes or opens anything by itself. */
export function PetWorkButton({ companion, open, onToggle, style }: PetWorkButtonProps) {
  const { attention, stopped } = companion.counts
  const badge = attention || (companion.watching ? stopped : 0)

  const summary = attention
    ? `, ${attention} need${attention === 1 ? 's' : ''} you`
    : companion.watching && stopped
      ? `, ${stopped} with unfinished tasks`
      : ''

  return (
    <button
      aria-expanded={open}
      aria-label={`Work panel${summary}`}
      data-slot="pet-work-button"
      onClick={event => {
        event.stopPropagation()
        onToggle()
      }}
      onKeyDown={event => event.stopPropagation()}
      onKeyUp={event => event.stopPropagation()}
      onPointerDown={event => event.stopPropagation()}
      onPointerMove={event => event.stopPropagation()}
      onPointerUp={event => event.stopPropagation()}
      style={{
        alignItems: 'center',
        background: 'var(--ui-bg-elevated)',
        border: '1px solid var(--ui-stroke-secondary)',
        borderRadius: 999,
        boxShadow: 'var(--shadow-nous)',
        color: 'var(--foreground)',
        cursor: 'pointer',
        display: 'inline-flex',
        height: 24,
        justifyContent: 'center',
        padding: 0,
        position: 'absolute',
        width: 24,
        ...style
      }}
      type="button"
    >
      <Clipboard aria-hidden style={{ height: 13, width: 13 }} />
      {badge > 0 && (
        <span
          aria-hidden
          style={{
            background: attention ? 'var(--ui-yellow)' : 'var(--ui-stroke-secondary)',
            borderRadius: 999,
            color: 'var(--ui-bg-elevated)',
            fontSize: 9,
            fontWeight: 700,
            minWidth: 12,
            position: 'absolute',
            right: -4,
            textAlign: 'center',
            top: -4
          }}
        >
          {badge > 9 ? '9+' : badge}
        </span>
      )}
    </button>
  )
}
