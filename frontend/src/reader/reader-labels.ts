/**
 * Panel-mode position label. A page with no enabled frames is read as the whole page (the backend
 * treats an empty result as "no panels, setup complete"), so it is labelled "Full page" rather than
 * a misleading "Frame 1/1".
 */
export function panelPositionLabel(pageNumber: number, frameIndex: number, enabledFrameCount: number): string {
  if (enabledFrameCount <= 0) return `Page ${pageNumber} · Full page`;
  const current = Math.min(Math.max(frameIndex, 0), enabledFrameCount - 1) + 1;
  return `Page ${pageNumber} · Frame ${current}/${enabledFrameCount}`;
}
