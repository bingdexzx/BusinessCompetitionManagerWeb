/** 在软键盘缩小可见区域时，保持当前输入框可见，不干预手动滚动或双指放大。 */
export function observeTouchViewport() {
  const viewport = window.visualViewport
  if (!viewport) return () => {}
  const media = window.matchMedia('(max-width: 640px), (pointer: coarse)')
  const root = document.documentElement
  let frame = 0
  const update = () => {
    cancelAnimationFrame(frame)
    frame = requestAnimationFrame(() => {
      const field = document.activeElement
      if (!media.matches || viewport.scale !== 1 ||
        !(field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement)) {
        root.style.removeProperty('--keyboard-inset')
        return
      }
      const { height, offsetTop } = viewport
      root.style.setProperty('--keyboard-inset', Math.max(0, innerHeight - height - offsetTop) + 'px')
      const rect = field.getBoundingClientRect()
      if (rect.bottom > offsetTop + height - 12 || rect.top < offsetTop + 12) {
        field.scrollIntoView({ block: 'center', inline: 'nearest' })
      }
    })
  }
  document.addEventListener('focusin', update)
  document.addEventListener('focusout', update)
  viewport.addEventListener('resize', update)
  return () => {
    cancelAnimationFrame(frame)
    document.removeEventListener('focusin', update)
    document.removeEventListener('focusout', update)
    viewport.removeEventListener('resize', update)
    root.style.removeProperty('--keyboard-inset')
  }
}
