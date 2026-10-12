import { atom } from 'nanostores'

import { persistBoolean, persistString, storedBoolean, storedString } from '@/lib/storage'

// Both preferences are global to this install, not per profile or connection.
const NAMES_KEY = 'hermes.desktop.pet-companion-names.v1'
const WATCH_UNTIL_KEY = 'hermes.desktop.pet-companion-watch-until.v1'

/** Watch mode is a bounded convenience, not a standing supervisor: it lapses on its own. */
export const PET_WATCH_MS = 4 * 60 * 60 * 1000

/** Session and task names reach an always-on-top window; hidden unless the user opts in. */
export const $petShowNames = atom(storedBoolean(NAMES_KEY, false))
$petShowNames.listen(show => persistBoolean(NAMES_KEY, show))

export const setPetShowNames = (show: boolean) => $petShowNames.set(show)

let watchTimer: ReturnType<typeof setTimeout> | undefined

function storedWatchUntil(): number {
  const until = Number(storedString(WATCH_UNTIL_KEY))

  return Number.isFinite(until) && until > Date.now() ? until : 0
}

function armWatch(until: number) {
  clearTimeout(watchTimer)
  watchTimer = until
    ? setTimeout(
        () => {
          persistString(WATCH_UNTIL_KEY, null)
          $petWatching.set(false)
        },
        Math.max(0, until - Date.now())
      )
    : undefined
}

/** Read-only observation of already-published signals. Never calls a model or a tool. */
export const $petWatching = atom(storedWatchUntil() > 0)
armWatch(storedWatchUntil())

export function setPetWatching(on: boolean, now = Date.now()) {
  const until = on ? now + PET_WATCH_MS : 0
  persistString(WATCH_UNTIL_KEY, until ? String(until) : null)
  armWatch(until)
  $petWatching.set(on)
}
