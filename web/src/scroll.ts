/** Where a page is scrolled to: a new one starts at its top, and going back returns to the old place. */
import { useEffect, useLayoutEffect, useRef } from 'react'
import { useLocation, useNavigationType } from 'react-router'

/** What a link can say about it, as the `state` of its address. */
export const SCROLL = {
  /** To the list from which one came. */
  back: { scroll: 'back' },
  /** Opens an entry beside its list. If the list stays in sight, so does its place. */
  beside: { scroll: 'beside' },
  /** Only changes a part of the page. */
  stay: { scroll: 'stay' },
}

const places = new Map<string, number>()

/** Scrolls down, also if the page is still loading and too short at first. */
function restore(top: number) {
  scrollTo(0, top)
  if (Math.abs(scrollY - top) < 2) return () => {}
  const grown = new ResizeObserver(() => {
    scrollTo(0, top)
    if (Math.abs(scrollY - top) < 2) end()
  })
  const timer = setTimeout(end, 2000)
  const byHand = ['wheel', 'touchstart', 'keydown', 'pointerdown'] as const
  function end() {
    grown.disconnect()
    clearTimeout(timer)
    for (const one of byHand) removeEventListener(one, end)
  }
  for (const one of byHand) addEventListener(one, end, { passive: true })
  grown.observe(document.body)
  return end
}

export function useScrollPlace() {
  const { key, pathname, search, hash, state } = useLocation()
  const type = useNavigationType()
  const page = pathname + search
  const now = useRef({ key, page, pathname })
  useEffect(() => {
    const keep = () => {
      places.set(now.current.key, scrollY)
      places.set(now.current.page, scrollY)
    }
    // After a reload the browser itself finds the place.
    const leave = () => { history.scrollRestoration = 'auto' }
    history.scrollRestoration = 'manual'
    addEventListener('scroll', keep, { passive: true })
    addEventListener('pagehide', leave)
    return () => {
      removeEventListener('scroll', keep)
      removeEventListener('pagehide', leave)
      leave()
    }
  }, [])
  useLayoutEffect(() => {
    const before = now.current
    now.current = { key, page, pathname }
    if (before.key === key || hash) return
    const how = (state as { scroll?: string } | null)?.scroll
    if (type === 'POP') return restore(places.get(key) ?? 0)
    if (how === 'back') return restore(places.get(page) ?? 0)
    if (how === 'beside') {
      const list = document.querySelector<HTMLElement>('[data-list]')
      if (list?.offsetParent) {
        const entry = document.querySelector('[data-entry]')
        if (entry && entry.getBoundingClientRect().top < 0) entry.scrollIntoView()
        return
      }
    } else if (how === 'stay' || before.pathname === pathname) return
    scrollTo(0, 0)
  }, [key])
}
