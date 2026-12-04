import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

/* "Phù Sa" token guard (2026-12). Reads the shipped stylesheets, so a later
 * edit that turns the shell dark again, spreads the forest beyond the one focal
 * surface, or points an alias away from the action green fails here before it
 * reaches a screenshot.
 *
 *   paper #F3F4F0 · ink #101915 · action green #157347
 *   forest #0F3D2E — only the page's single focal panel (and the login art)
 *   grain  #E0A21B — "you are here" / the bottleneck
 *   light sidebar; the active row is an ink slab with a grain dot. */

// Vitest does not load CSS (and `?raw` of a .css comes back empty), so read from disk.
const read = (p: string) => readFileSync(new URL(p, import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
const FILES = {
  'theme.css': read('./theme.css'),
  'styles.css': read('./styles.css'),
  'visual-refresh.css': read('./visual-refresh.css'),
  'farmer/tokens.css': read('./farmer/tokens.css'),
  'farmer/farmer.css': read('./farmer/farmer.css'),
}

/** The selector of the rule that contains position `i`. */
function selectorAt(css: string, i: number): string {
  const open = css.lastIndexOf('{', i)
  const start = Math.max(css.lastIndexOf('}', open), css.lastIndexOf('{', open - 1)) + 1
  return css.slice(start, open).trim()
}
function uses(pattern: RegExp) {
  const out: { file: string; selector: string }[] = []
  for (const [file, css] of Object.entries(FILES)) {
    for (const m of css.matchAll(pattern)) out.push({ file, selector: selectorAt(css, m.index!) })
  }
  return out
}
/** Token value as finally declared in theme.css (the last declaration wins). */
const token = (name: string) => {
  const all = [...FILES['theme.css'].matchAll(new RegExp(`${name}:\\s*([^;]+);`, 'g'))]
  return all.length ? all[all.length - 1][1].trim().toLowerCase() : ''
}

// `.avatar` is the initials chip in the Management sidebar footer (App.tsx, `.sidebar__foot`).
const NAVIGATION = /(^|[\s,])(:root|\.fw)\s*$|sidebar|\.nav\b|\.brand|\.avatar|fw-side|fw-nav|fw-bottom/
// The forest is the focal surface: the focal panel, its progress rail, the
// accented KPI, the farm band, the farmer home's season panel and the login art.
const FOCAL = /(^|[\s,])(:root|\.fw)\s*$|ph-focal|ph-progress|kpi--accent|fw-farm__band|fw-home-focal|login/

describe('Phù Sa palette', () => {
  it('core tokens hold the approved values', () => {
    expect(token('--ac-paper')).toBe('#f3f4f0')
    expect(token('--ac-ink')).toBe('#101915')
    expect(token('--ac-work')).toBe('#157347')
    expect(token('--ac-cta')).toBe('#157347')
    expect(token('--ac-forest')).toBe('#0f3d2e')
    expect(token('--ac-grain')).toBe('#e0a21b')
  })

  it('the sidebar is light, with an ink active row and a grain marker', () => {
    expect(token('--ac-sidebar')).toBe('#ffffff')
    expect(token('--ac-sidebar-active')).toBe('#101915')
    expect(token('--ac-sidebar-marker')).toBe('#e0a21b')
  })

  it('sidebar tokens are only used by navigation rules', () => {
    const offenders = uses(/var\(--(ac-sidebar[\w-]*|fw-navbar[\w-]*)\)/g).filter((u) => !NAVIGATION.test(u.selector))
    expect(offenders).toEqual([])
  })

  it('the forest is only used by the focal surface', () => {
    const offenders = uses(/var\(--ac-forest(-2)?\)/g).filter((u) => !FOCAL.test(u.selector))
    expect(offenders).toEqual([])
  })

  it('both apps map their accent aliases to the action green', () => {
    const styles = FILES['styles.css'], farmer = FILES['farmer/tokens.css']
    for (const alias of ['--accent', '--brand', '--brand-strong', '--brand-soft']) {
      expect(styles.match(new RegExp(`${alias}:\\s*var\\((--[\\w-]+)\\)`))?.[1], alias).toMatch(/^--ac-(work|cta)/)
    }
    for (const alias of ['--fw-accent', '--fw-accent-deep', '--fw-accent-soft']) {
      expect(farmer.match(new RegExp(`${alias}:\\s*var\\((--[\\w-]+)\\)`))?.[1], alias).toMatch(/^--ac-work/)
    }
  })

  it('semantic "done" green is the positive role family, not the forest', () => {
    expect(token('--ac-success')).toBe('var(--ac-role-positive-ink)')
    expect(token('--ac-success-mark')).toBe('var(--ac-role-positive-line)')
    expect(FILES['farmer/tokens.css']).toMatch(/--fw-ok:\s*var\(--ac-success-mark\)/)
  })
})
