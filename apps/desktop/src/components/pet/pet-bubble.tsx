import { useStore } from '@nanostores/react'

import { AlertCircle, Clock } from '@/lib/icons'
import { $petActivity } from '@/store/pet'
import { $petCompanion, $petRedact, $petStale } from '@/store/pet-companion'
import { $petPluginMessage } from '@/store/pet-plugin-messages'
import { $petStatus, openPetStatusSession, type PetStatus } from '@/store/pet-status'

export interface PetBubbleProps {
  showStatus?: boolean
  onOpen?: (target: string, scope: string) => void
}

/**
 * Stable facts from the main renderer. Plugin SDK lines are personality: they may only fill an idle bubble,
 * never replace connection state, staleness, attention, outcomes, work or Watch's unfinished-work line.
 */
export function PetBubble({ showStatus = true, onOpen = openPetStatusSession }: PetBubbleProps = {}) {
  const status = useStore($petStatus)
  const activity = useStore($petActivity)
  const plugin = useStore($petPluginMessage)
  const stale = useStore($petStale)
  const redact = useStore($petRedact)
  const companion = useStore($petCompanion)

  // Older payloads still carry activity. Keep their attention/error priority without inventing detail.
  const fallback: PetStatus | null = activity.awaitingInput
    ? { scope: '', text: 'Input needed — open Hermes', tone: 'wait' }
    : activity.error
      ? { scope: '', text: 'An operation failed — open Hermes', tone: 'error' }
      : null

  const base = status ?? fallback
  // Older payloads carry no kind: only a plain "Ready" counts as idle for them.
  const idle = !base || base.kind === 'idle' || (base.kind === undefined && !base.beat && base.text === 'Ready')
  const stopped = companion?.watching ? companion.counts.stopped : 0

  // Silence is not failure: say the mirror may be old, offer nothing to click, never imply the agent died.
  const core: PetStatus | null = stale
    ? { scope: base?.scope ?? '', text: 'Status may be out of date', tone: 'wait', kind: 'connection' }
    : idle && stopped > 0
      ? {
          scope: base?.scope ?? '',
          text: `Watching — ${stopped} session${stopped === 1 ? '' : 's'} with unfinished tasks`,
          tone: 'info',
          kind: 'work'
        }
      : base

  const pluginWins = plugin && !stale && stopped === 0 && idle
  const text = pluginWins ? plugin.text : showStatus ? core?.text : undefined

  if (!text) {
    return null
  }

  const tone = pluginWins ? plugin.tone : (core?.tone ?? 'info')
  const Glyph = tone === 'error' ? AlertCircle : tone === 'wait' ? Clock : null
  const target = !pluginWins && showStatus ? core?.target : undefined

  const content = (
    <>
      {pluginWins && <span style={{ color: 'var(--ui-text-secondary)', fontSize: 9 }}>{plugin.pluginName}</span>}
      <span style={{ alignItems: 'flex-start', display: 'flex', gap: 5 }}>
        {Glyph && (
          <Glyph
            aria-hidden
            style={{
              color: tone === 'error' ? 'var(--ui-red)' : 'var(--ui-yellow)',
              flex: 'none',
              height: 13,
              width: 13
            }}
          />
        )}
        <span>{text}</span>
      </span>
      {!pluginWins && !redact && core?.detail && (
        <span style={{ color: 'var(--ui-text-secondary)', fontSize: 10 }}>{core.detail}</span>
      )}
      {target && <span style={{ color: 'var(--ui-text-secondary)', fontSize: 10 }}>{core?.action}</span>}
    </>
  )

  const style = {
    background: 'var(--ui-bg-elevated)',
    border: '1px solid var(--ui-stroke-secondary)',
    borderRadius: 10,
    boxShadow: 'var(--shadow-nous)',
    color: 'var(--foreground)',
    display: 'inline-flex',
    flexDirection: 'column' as const,
    fontFamily: 'inherit',
    fontSize: 11,
    fontWeight: 500,
    gap: 3,
    lineHeight: 1.3,
    maxWidth: 'min(220px, calc(100vw - 16px))',
    maxHeight: 132,
    overflow: 'hidden',
    overflowWrap: 'anywhere' as const,
    padding: '5px 8px',
    textAlign: 'left' as const,
    whiteSpace: 'normal' as const,
    width: 'max-content'
  }

  if (target && core) {
    return (
      <button
        aria-label={`${core.action ?? 'Open session'}: ${(!redact && core.detail) || text}`}
        onClick={event => {
          event.stopPropagation()
          onOpen(target, core.scope)
        }}
        onKeyDown={event => event.stopPropagation()}
        onKeyUp={event => event.stopPropagation()}
        onPointerDown={event => event.stopPropagation()}
        onPointerMove={event => event.stopPropagation()}
        onPointerUp={event => event.stopPropagation()}
        style={{ ...style, cursor: 'pointer', pointerEvents: 'auto' }}
        type="button"
      >
        {content}
      </button>
    )
  }

  return (
    <div
      data-pet-plugin={pluginWins ? plugin.pluginId : undefined}
      data-slot={pluginWins ? 'pet-plugin-bubble' : 'pet-status-bubble'}
      style={{ ...style, pointerEvents: 'none' }}
    >
      {content}
    </div>
  )
}
