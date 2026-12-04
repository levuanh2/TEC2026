/* Demo account picker on the login screen (Round 20).
 *
 * Mirrors the Android quick-login choice — "Nông hộ demo" / "Quản lý HTX demo" —
 * for the two existing demo accounts that hold the HTX-DEMO-001 data. It only
 * fills the email and moves the focus to the password field: no password is in
 * this file, in the bundle or in any env flag, and the user still types it.
 *
 * Off unless the build sets VITE_DEMO_ACCOUNTS_ENABLED=true, so merging this
 * does not change the production login screen by itself.
 */

export const DEMO_ACCOUNTS = [
  { id: 'farmer', label: 'Nông hộ demo', hint: 'Nhật ký, vụ mùa và Carbon của một nông hộ', email: 'farmer@agricarbon.local' },
  { id: 'manager', label: 'Quản lý HTX demo', hint: 'Toàn bộ nông hộ của HTX demo', email: 'manager@agricarbon.local' },
] as const

export type DemoAccount = (typeof DEMO_ACCOUNTS)[number]

export function demoAccountsEnabled(env: Record<string, unknown> = import.meta.env): boolean {
  return env.VITE_DEMO_ACCOUNTS_ENABLED === 'true'
}

export function DemoAccountPicker({ selected, onPick }: { selected: DemoAccount['id'] | null; onPick: (account: DemoAccount) => void }) {
  return (
    <div className="demo-accounts" role="group" aria-labelledby="demo-accounts-title" data-testid="demo-accounts">
      <p id="demo-accounts-title" className="demo-accounts__title">Tài khoản trình diễn</p>
      <div className="demo-accounts__list">
        {DEMO_ACCOUNTS.map((account) => (
          <button
            key={account.id}
            type="button"
            className="demo-accounts__item"
            aria-pressed={selected === account.id}
            data-account={account.id}
            onClick={() => onPick(account)}
          >
            <strong>{account.label}</strong>
            <span>{account.hint}</span>
          </button>
        ))}
      </div>
      <p className="demo-accounts__note">Chọn tài khoản để điền email, sau đó nhập mật khẩu được cấp cho buổi trình diễn.</p>
    </div>
  )
}
