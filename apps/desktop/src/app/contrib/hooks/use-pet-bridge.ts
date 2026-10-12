import { useEffect, useRef } from 'react'

import { setPetActivity } from '@/store/pet'
import { setPetReviewHandler, startPetCompanion } from '@/store/pet-companion'
import { setPetScale } from '@/store/pet-gallery'
import { setPetOverlayOpenAppHandler, setPetOverlayScaleHandler, setPetOverlaySubmitHandler } from '@/store/pet-overlay'
import { openPetStatusSession, setPetStatusOpenHandler, startPetStatus } from '@/store/pet-status'
import { $workingSessionIds } from '@/store/session-states'
import { isAuxiliaryWindow } from '@/store/windows'

import type { SubmitTextOptions } from '../../session/hooks/use-prompt-actions/utils'
import type { GatewayRequester } from '../types'

/**
 * Mirror "any open session is running the agent" into the pet's `busy` flag.
 *
 * `toolRunning` / `reasoning` are set only inside the per-session message-stream
 * hook (`use-message-stream/gateway-event.ts`), which is mounted for the
 * foreground session alone — so a background session running tools left the pet
 * stuck in `idle` (#84282). `$workingSessionIds` is a store-level computed over
 * every session's authoritative `busy` state (the same cross-session source
 * `$attentionSessionIds` provides for the `waiting` pose), so it stays live
 * regardless of which session is rendered. `derivePetState` maps `busy` to the
 * `run` pose, so any working session — foreground or background — now animates
 * the pet, while the foreground stream's finer `toolRunning` / `reasoning`
 * signals still refine run-vs-review for the visible session.
 */
export function syncPetBusyFromSessions(): void {
  setPetActivity({ busy: $workingSessionIds.get().length > 0 })
}

interface PetBridgeParams {
  requestGateway: GatewayRequester
  resumeSession: (sessionId: string) => Promise<unknown> | unknown
  submitText: (text: string, options?: SubmitTextOptions) => Promise<unknown> | unknown
}

/**
 * Wires the popped-out pet overlay back into the app: submit a prompt, resize,
 * and open the exact scoped session, plus publishing the shared status summary.
 * Handlers register ONCE through refs tracking the
 * latest callbacks — re-registering on identity churn leaves a nulled-handler
 * window that can drop a submit. Primary window only.
 */
export function usePetBridge({ requestGateway, resumeSession, submitText }: PetBridgeParams): void {
  const submitTextRef = useRef(submitText)
  submitTextRef.current = submitText
  const resumeSessionRef = useRef(resumeSession)
  resumeSessionRef.current = resumeSession
  const requestGatewayRef = useRef(requestGateway)
  requestGatewayRef.current = requestGateway

  useEffect(() => {
    if (isAuxiliaryWindow()) {
      return
    }

    setPetOverlaySubmitHandler(text => void submitTextRef.current(text))
    // Alt+wheel resize from the popped-out pet — persist through this window's
    // gateway (the overlay has none) so it survives restart.
    setPetOverlayScaleHandler(scale => setPetScale(requestGatewayRef.current, scale))
    setPetStatusOpenHandler(id => {
      void Promise.resolve(resumeSessionRef.current(id)).catch(error => {
        console.warn('Could not open the pet session.', error)
      })
    })
    setPetOverlayOpenAppHandler(openPetStatusSession)
    // An explicit "Ask agent to review" goes through the ordinary prompt pipeline with an explicit
    // runtime + stored session pair. `attachments: []` is deliberate: omitting it would attach whatever
    // is staged in the main composer to a background session.
    setPetReviewHandler(({ onAccepted, runtimeId, storedSessionId, text }) =>
      submitTextRef.current(text, { attachments: [], onAccepted, sessionId: runtimeId, storedSessionId })
    )
    const stopStatus = startPetStatus()
    // After status: it reads the retired-state set that startPetStatus settles first.
    const stopCompanion = startPetCompanion()

    return () => {
      stopCompanion()
      stopStatus()
      setPetReviewHandler(null)
      setPetStatusOpenHandler(null)
      setPetOverlaySubmitHandler(null)
      setPetOverlayOpenAppHandler(null)
      setPetOverlayScaleHandler(null)
    }
  }, [])
}
