// Pure geometry for the native overlay's expandable work panel. The pet's bottom-centre is the anchor:
// the window grows up and sideways around it, and main's work-area clamp may then shift it if the
// screen cannot hold the panel. Expanded rects are never persisted.
export interface OverlayRect {
  x: number
  y: number
  width: number
  height: number
}

export const PANEL_WIDTH = 304
export const PANEL_HEIGHT = 380
const PANEL_GAP = 8
const PANEL_MARGIN = 16

export const expandedOverlaySize = (collapsed: Pick<OverlayRect, 'height' | 'width'>) => ({
  height: collapsed.height + PANEL_HEIGHT + PANEL_GAP,
  width: Math.max(collapsed.width, PANEL_WIDTH + PANEL_MARGIN)
})

function aroundAnchor(from: OverlayRect, size: Pick<OverlayRect, 'height' | 'width'>): OverlayRect {
  return {
    ...size,
    x: Math.round(from.x + from.width / 2 - size.width / 2),
    y: Math.round(from.y + from.height - size.height)
  }
}

export const expandedOverlayRect = (collapsed: OverlayRect): OverlayRect =>
  aroundAnchor(collapsed, expandedOverlaySize(collapsed))

/** Collapse back around the pet's current anchor (used when the user moved the pet while expanded). */
export const collapsedOverlayRect = (expanded: OverlayRect, size: Pick<OverlayRect, 'height' | 'width'>): OverlayRect =>
  aroundAnchor(expanded, size)
