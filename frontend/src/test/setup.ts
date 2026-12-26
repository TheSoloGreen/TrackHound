import '@testing-library/jest-dom/vitest'
import { afterEach, vi } from 'vitest'
import { cleanup } from '@testing-library/react'

// jsdom has no scrolling implementation. Navigation tests assert the calls.
window.scrollTo = vi.fn()
afterEach(cleanup)
