import type { TodoItem } from '@/lib/todos'
import { $retainedTodosBySession, $todoRevisionsBySession, $todosBySession } from '@/store/todos'

export interface PetTaskFacts {
  done: number
  total: number
  /** Pending or in-progress items, in-progress first. Raw content: callers must sanitize before display. */
  unfinished: TodoItem[]
  /** `live` is the running turn's list; `snapshot` is the last revisioned list kept in this window's memory. */
  source: 'live' | 'snapshot'
  revision: number | null
}

/**
 * Task counts for one runtime session. While a turn runs the live list is freshest; once it stops the
 * live panel drops an unfinished list, so the retained snapshot is the only record of what is left.
 * Cancelled items count toward neither side, matching the sidebar's X/Y.
 */
export function petTaskFacts(runtimeId: string, busy: boolean): PetTaskFacts | null {
  const live = $todosBySession.get()[runtimeId]
  const retained = $retainedTodosBySession.get()[runtimeId]

  const picks: Array<[TodoItem[] | undefined, PetTaskFacts['source']]> = busy
    ? [
        [live, 'live'],
        [retained, 'snapshot']
      ]
    : [
        [retained, 'snapshot'],
        [live, 'live']
      ]

  for (const [list, source] of picks) {
    const counted = list?.filter(todo => todo.status !== 'cancelled') ?? []

    if (counted.length) {
      const open = counted.filter(todo => todo.status === 'pending' || todo.status === 'in_progress')

      return {
        done: counted.filter(todo => todo.status === 'completed').length,
        revision: $todoRevisionsBySession.get()[runtimeId] ?? null,
        source,
        total: counted.length,
        unfinished: [
          ...open.filter(todo => todo.status === 'in_progress'),
          ...open.filter(todo => todo.status === 'pending')
        ]
      }
    }
  }

  return null
}
