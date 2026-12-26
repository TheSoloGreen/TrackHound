import { useLayoutEffect, useRef, useState } from 'react'
import { useLocation, useNavigationType } from 'react-router-dom'

type Spot = {
  url: string
  top: number
  anchor?: string
  nested: [string, number][]
  panels: string[]
}

function identity(element: Element) {
  if (element.tagName === 'SUMMARY') return element.parentElement?.id ? 'panel-' + element.parentElement.id : ''
  return element.getAttribute('data-return-id') || element.id || element.getAttribute('href') || element.getAttribute('aria-label') || ''
}

function hiddenBehindNavigation(target: HTMLElement) {
  const nav = document.querySelector('.main-nav')
  if (!nav || getComputedStyle(nav).position !== 'fixed' || target.closest('dialog,.main-nav')) return
  const rect = target.getBoundingClientRect()
  const bottom = nav.getBoundingClientRect().top - 12
  if (rect.bottom > bottom || rect.top < 28) {
    target.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' })
  }
}

/** In-memory only. A new session never restores a previous user's location or filters. */
export function usePageMemory(account: number | undefined) {
  const location = useLocation()
  const action = useNavigationType()
  const [unavailable, setUnavailable] = useState(false)
  const memory = useRef(new Map<string, Spot>())
  const previous = useRef('')
  const clicked = useRef(false)
  useLayoutEffect(() => {
    const saved = history.scrollRestoration
    history.scrollRestoration = 'manual'
    memory.current.clear()
    let keyboard = false
    function key(e: KeyboardEvent) { keyboard = e.key === 'Tab' }
    function pointer() { keyboard = false }
    function focus(e: FocusEvent) {
      const target = e.target
      if (keyboard && target instanceof HTMLElement) {
        requestAnimationFrame(() => { if (target === document.activeElement) hiddenBehindNavigation(target) })
      }
    }
    document.addEventListener('keydown', key, true)
    document.addEventListener('pointerdown', pointer, true)
    document.addEventListener('focusin', focus)
    return () => {
      history.scrollRestoration = saved
      document.removeEventListener('keydown', key, true)
      document.removeEventListener('pointerdown', pointer, true)
      document.removeEventListener('focusin', focus)
    }
  }, [account])

  useLayoutEffect(() => {
    const store = memory.current
    const url = location.pathname + location.search
    const spot = action === 'POP' ? store.get(location.key)
      : location.state?.resume ? [...store.values()].reverse().find(s => s.url === url) : undefined
    const previousUrl = previous.current
    const changedSection = previousUrl.split('?')[0] !== location.pathname
    const params = new URLSearchParams(location.search)
    const prior = new URLSearchParams(previousUrl.slice(previousUrl.indexOf('?') + 1))
    const enteredDetail = ['file_id', 'job', 'edit', 'history'].some(key =>
      params.get(key) !== prior.get(key))
    const paged = ['page', 'offset', 'edits_offset'].some(key => params.get(key) !== prior.get(key))
    const nav = clicked.current
    previous.current = url
    clicked.current = false
    setUnavailable(false)

    const targets = 'main [data-return-id], main a[href], main summary, main button[id], main input[aria-label], main select[aria-label]'
    function remember(element: Element | null) {
      const origin = element?.closest(targets)
      store.delete(location.key)
      if (store.size >= 60) store.delete(store.keys().next().value!)
      store.set(location.key, { url, top: window.scrollY, anchor: origin ? identity(origin) : undefined,
        nested: [...document.querySelectorAll<HTMLElement>('[data-scroll-key]')].map(
          el => [el.dataset.scrollKey!, el.scrollTop]),
        panels: [...document.querySelectorAll<HTMLDetailsElement>('main details[open][id]')].map(el => el.id),
      })
    }
    function clickedLink(e: MouseEvent) {
      if (!(e.target instanceof Element) || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return
      const link = e.target.closest('a, [data-return-id]')
      clicked.current = !!link?.closest('header')
      if (link) remember(link)
    }
    function leaving() { remember(document.activeElement) }
    document.addEventListener('click', clickedLink, true)
    window.addEventListener('popstate', leaving, true)
    let dispose = () => {}
    if (spot && spot.url === url) {
      let timer = 0
      const cancel = () => {
        observer.disconnect()
        window.clearTimeout(timer)
        for (const name of ['pointerdown', 'wheel', 'keydown', 'touchstart']) window.removeEventListener(name, cancel, true)
      }
      const restore = (fallback = false) => {
        for (const id of spot.panels) {
          const el = document.getElementById(id)
          if (el instanceof HTMLDetailsElement && !el.open) el.open = true
        }
        const target = spot.anchor && [...document.querySelectorAll<HTMLElement>(targets)]
          .find(el => identity(el) === spot.anchor)
        if (!fallback && !target && (spot.anchor || document.documentElement.scrollHeight < spot.top + window.innerHeight)) return
        cancel()
        for (const [id, position] of spot.nested) {
          const el = [...document.querySelectorAll<HTMLElement>('[data-scroll-key]')].find(node => node.dataset.scrollKey === id)
          if (el) el.scrollTop = position
        }
        window.scrollTo(0, spot.top)
        if (target) {
          target.focus({preventScroll: true})
          const rect = target.getBoundingClientRect()
          if (rect.top < 0 || rect.bottom > window.innerHeight) target.scrollIntoView({block: 'center'})
          hiddenBehindNavigation(target)
        } else if (spot.anchor && /^(?:files?|scan|job|show|edit|dubs)-/.test(spot.anchor)) {
          setUnavailable(true)
          window.scrollTo(0, 0)
          document.getElementById('content')?.focus({preventScroll:true})
        }
      }
      const observer = new MutationObserver(() => restore())
      observer.observe(document.getElementById('content')!, {childList: true, subtree: true})
      timer = window.setTimeout(() => restore(true), 2500)
      for (const name of ['pointerdown', 'wheel', 'keydown', 'touchstart']) window.addEventListener(name, cancel, true)
      restore()
      dispose = cancel
    } else if (changedSection || nav || enteredDetail || (paged && action !== 'REPLACE')) {
      window.scrollTo(0, 0)
      if (previousUrl) document.getElementById('content')?.focus({preventScroll: true})
    }
    return () => {
      document.removeEventListener('click', clickedLink, true)
      window.removeEventListener('popstate', leaving, true)
      dispose()
    }
  }, [location, action, account])
  return unavailable
}
