// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

/* Round 20: the login screen offers the two demo accounts like the Android app,
 * but only fills the email. The password is typed by the user; none ships in
 * the bundle. Off unless VITE_DEMO_ACCOUNTS_ENABLED=true. */

const signIn = vi.fn(async (_email: string, _password: string) => null)

vi.mock('./api/auth', () => ({
  onSignOutOutcome: () => () => {},
  confirmSignOut: async () => false,
  canConfirmSignOut: () => true,
  onAuthEnded: () => () => {},
  onSessionRefreshed: () => () => {},
  onSessionReplaced: () => () => {},
  restoreSession: async () => null,
  signIn: (email: string, password: string) => signIn(email, password),
  signOut: vi.fn(),
  mustChangePassword: () => false,
}))
vi.mock('./api/me', () => ({ getMe: async () => null, readViewerHint: () => null, writeViewerHint: () => {}, clearViewerHint: () => {} }))
vi.mock('./api/farms', async (orig) => ({ ...(await orig<object>()), usingMockData: false }))

const { default: App } = await import('./App')
const { DEMO_ACCOUNTS, demoAccountsEnabled } = await import('./components/DemoAccountPicker')

beforeEach(() => {
  history.replaceState({}, '', '/login')
  vi.stubEnv('VITE_SUPABASE_URL', 'http://127.0.0.1:54321')
  vi.stubEnv('VITE_SUPABASE_PUBLISHABLE_KEY', 'sb_publishable_test')
})
afterEach(() => { cleanup(); vi.unstubAllEnvs(); signIn.mockClear() })

const email = () => screen.getByLabelText('Email') as HTMLInputElement
const password = () => screen.getByLabelText('Mật khẩu') as HTMLInputElement

describe('demo account picker on the login screen', () => {
  it('is off by default: the plain login form only', async () => {
    render(<App />)
    await screen.findByRole('heading', { name: 'Đăng nhập' })
    expect(screen.queryByTestId('demo-accounts')).toBeNull()
    expect(demoAccountsEnabled('false')).toBe(false)
    expect(demoAccountsEnabled('true')).toBe(true)
  })

  it('fills the farmer email, clears and focuses the password, and signs in with what the user typed', async () => {
    vi.stubEnv('VITE_DEMO_ACCOUNTS_ENABLED', 'true')
    render(<App />)
    const farmer = await screen.findByRole('button', { name: /Nông hộ demo/ })
    fireEvent.change(password(), { target: { value: 'left-over' } })
    fireEvent.click(farmer)
    expect(email().value).toBe('farmer@agricarbon.local')
    expect(password().value).toBe('')
    expect(document.activeElement).toBe(password())
    expect(farmer.getAttribute('aria-pressed')).toBe('true')
    fireEvent.change(password(), { target: { value: 'typed-by-user' } })
    fireEvent.click(screen.getByRole('button', { name: 'Đăng nhập' }))
    await waitFor(() => expect(signIn).toHaveBeenCalledWith('farmer@agricarbon.local', 'typed-by-user'))
  })

  it('switches to the manager account and drops the selection when the email is edited by hand', async () => {
    vi.stubEnv('VITE_DEMO_ACCOUNTS_ENABLED', 'true')
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /Nông hộ demo/ }))
    const manager = screen.getByRole('button', { name: /Quản lý HTX demo/ })
    fireEvent.click(manager)
    expect(email().value).toBe('manager@agricarbon.local')
    expect(manager.getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByRole('button', { name: /Nông hộ demo/ }).getAttribute('aria-pressed')).toBe('false')
    fireEvent.input(email(), { target: { value: 'someone@example.test' } })
    expect(manager.getAttribute('aria-pressed')).toBe('false')
  })

  it('carries emails only: no password field in the demo account list', () => {
    expect(DEMO_ACCOUNTS.map((a) => a.email)).toEqual(['farmer@agricarbon.local', 'manager@agricarbon.local'])
    for (const account of DEMO_ACCOUNTS) expect(Object.keys(account).sort()).toEqual(['email', 'hint', 'id', 'label'])
  })
})
