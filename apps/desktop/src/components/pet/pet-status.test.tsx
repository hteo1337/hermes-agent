import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import { usePetBridge } from '@/app/contrib/hooks/use-pet-bridge'
import { PetBubble } from '@/components/pet/pet-bubble'
import { createClientSessionState } from '@/lib/chat-runtime'
import { $petActivity } from '@/store/pet'
import { setPetShowNames } from '@/store/pet-companion-prefs'
import { mirrorPetPluginMessages, resetPetPluginMessages } from '@/store/pet-plugin-messages'
import { $activeGatewayProfile } from '@/store/profile'
import { clearApprovalRequest, setApprovalRequest } from '@/store/prompts'
import { $activeSessionId, $connection, $gatewayState, $sessions } from '@/store/session'
import { clearAllSessionStates, publishSessionState } from '@/store/session-states'

it('keeps scoped attention above completion and plugins, and opens only the current input session', () => {
  vi.useFakeTimers()
  const resume = vi.fn()
  const parentPointer = vi.fn()
  const parentKey = vi.fn()

  function Surface() {
    usePetBridge({ requestGateway: vi.fn(), resumeSession: resume, submitText: vi.fn() })

    return (
      <div onKeyDown={parentKey} onPointerDown={parentPointer}>
        <PetBubble />
      </div>
    )
  }

  clearAllSessionStates()
  $gatewayState.set('open')
  $sessions.set([
    { id: 'working', title: 'Current work', profile: 'default' } as never,
    { id: 'waiting', title: 'Review changes', profile: 'default' } as never
  ])
  $activeSessionId.set('working-runtime')
  publishSessionState('working-runtime', { ...createClientSessionState('working'), busy: true })
  publishSessionState('waiting-runtime', { ...createClientSessionState('waiting'), needsInput: true })
  setApprovalRequest({ sessionId: 'waiting-runtime', requestId: 'approve', command: 'private', description: 'private' })
  $petActivity.set({ celebrate: true })
  mirrorPetPluginMessages([
    {
      pluginId: 'example',
      pluginName: 'Example',
      text: 'chatter',
      tone: 'info',
      expiresAt: Date.now() + 30000
    } as never
  ])
  const view = render(<Surface />)

  try {
    expect(screen.getByText('1 approval pending')).toBeTruthy()
    expect(screen.queryByText('chatter')).toBeNull()
    // Session titles stay out of the always-on-top bubble until the user opts in.
    expect(screen.getByText('1 other session working')).toBeTruthy()
    act(() => setPetShowNames(true))
    expect(screen.getByText('Review changes · 1 other session working')).toBeTruthy()
    act(() => vi.advanceTimersByTime(31000))
    expect(screen.getByText('1 approval pending')).toBeTruthy()
    const button = screen.getByRole('button', { name: /Open session to review/i })
    fireEvent.pointerDown(button, { button: 0 })
    fireEvent.keyDown(button, { key: 'Enter' })
    expect(parentPointer).not.toHaveBeenCalled()
    expect(parentKey).not.toHaveBeenCalled()
    fireEvent.click(button)
    expect(resume).toHaveBeenCalledWith('waiting')
    act(() => $activeGatewayProfile.set('work'))
    expect(screen.queryByText('1 approval pending')).toBeNull()
    fireEvent.click(button)
    expect(resume).toHaveBeenCalledTimes(1)
    act(() => $activeGatewayProfile.set('default'))
    expect(screen.getByText('1 approval pending')).toBeTruthy()
    act(() =>
      $connection.set({
        connectionId: 'different-source',
        profile: 'default',
        mode: 'remote',
        wsUrl: 'ws://localhost/fixture'
      } as never)
    )
    expect(screen.queryByText('1 approval pending')).toBeNull()
    act(() => $connection.set(null))
    act(() => $sessions.set([]))
    fireEvent.click(button)
    expect(resume).toHaveBeenCalledTimes(1)
    act(() => $gatewayState.set('closed'))
    expect(screen.queryByText('1 approval pending')).toBeNull()
    act(() => {
      clearApprovalRequest()
      publishSessionState('waiting-runtime', createClientSessionState('waiting'))
      $gatewayState.set('open')
      $sessions.set([{ id: 'working', title: 'api_key unsafe-label', profile: 'default' } as never])
    })
    const base = { ...createClientSessionState('working'), busy: true, streamId: 'live' }

    for (const [part, phase] of [
      [{ type: 'tool-call', toolName: 'terminal', toolCallId: 'tool', args: {}, argsText: '{}' }, 'Running a tool'],
      [{ type: 'reasoning', text: 'private content' }, 'Reviewing'],
      [{ type: 'text', text: 'private content' }, 'Working']
    ] as const) {
      act(() =>
        publishSessionState('working-runtime', {
          ...base,
          messages: [{ id: 'live', role: 'assistant', parts: [part] } as never]
        })
      )
      expect(screen.getByText(phase)).toBeTruthy()
      expect(screen.getByText('Session')).toBeTruthy()
      expect(screen.queryByText('private content')).toBeNull()
    }

    act(() =>
      publishSessionState('working-runtime', {
        ...base,
        busy: false,
        streamId: null,
        messages: [
          { id: 'live', role: 'assistant', parts: [], completedAt: 1, error: 'private failure details' } as never
        ]
      })
    )
    expect(screen.getByText('Turn failed')).toBeTruthy()
    act(() => vi.advanceTimersByTime(6000))
    expect(screen.queryByText('Turn failed')).toBeNull()
  } finally {
    view.unmount()
    cleanup()
    clearApprovalRequest()
    clearAllSessionStates()
    resetPetPluginMessages()
    $sessions.set([])
    $activeSessionId.set(null)
    $petActivity.set({})
    setPetShowNames(false)
    $gatewayState.set('idle')
    $connection.set(null)
    $activeGatewayProfile.set('default')
    vi.useRealTimers()
  }
})
