import type { ReactNode } from 'react'

/* "Phù Sa" building blocks shared by Management and Farmer (2026-12).
 *
 * FocalPanel is the ONE dark surface a page may have: the figure that matters,
 * on the forest, with a quiet paddy-field texture instead of a stock photo.
 * MrvPipeline draws season progress as counted stages and marks the stage
 * with the largest drop as the bottleneck — both from data the page already
 * read; neither invents a number it was not given. */

/** Paddy plots seen from above: thin bunds and one canal. Decorative only. */
export function PaddyTexture() {
  return (
    <svg className="ph-focal__paddy" viewBox="0 0 800 300" preserveAspectRatio="xMaxYMid slice" aria-hidden="true" focusable="false">
      <g fill="none" stroke="rgb(255 255 255 / 7.5%)" strokeWidth="1.2">
        <path d="M380 0 360 300M470 0 455 300M560 0 548 300M640 0 638 300M720 0 726 300" />
        <path d="M360 52 C450 46 560 60 800 50M357 108 C470 100 590 118 800 104M352 164 C480 158 600 170 800 160M348 222 C470 214 610 230 800 214" />
        <path d="M470 108 C480 126 476 148 470 164M640 164 C650 186 648 206 642 222M560 0 C570 20 566 38 560 52" />
      </g>
      <g fill="rgb(255 255 255 / 3.5%)">
        <path d="M455 164 548 170 545 222 452 216Z" /><path d="M638 52 724 50 726 104 640 108Z" /><path d="M548 222 642 222 640 300 546 300Z" />
      </g>
      <path d="M300 300 C380 240 420 200 520 190 S700 150 800 120" fill="none" stroke="rgb(224 162 27 / 28%)" strokeWidth="2" />
    </svg>
  )
}

export function FocalPanel({ children, single, label, className }: { children: ReactNode; single?: boolean; label?: string; className?: string }) {
  return (
    <section className={`ph-focal${single ? ' ph-focal--single' : ''}${className ? ` ${className}` : ''}`} aria-label={label}>
      <PaddyTexture />
      {children}
    </section>
  )
}

export interface PipelineStage {
  key: string
  /** Short group word above the stage name. */
  group: string
  name: string
  /** null while unknown (a source failed or is loading) — never shown as 0. */
  value: number | null
}

/** Counted stages over one total. The bottleneck is the stage that loses the
 *  most seasons compared with the stage before it (ties: the earliest). */
export function MrvPipeline({ title, note, total, stages, unknownLabel = 'Chưa có số liệu' }: {
  title: string
  note?: string
  total: number | null
  stages: PipelineStage[]
  unknownLabel?: string
}) {
  let bottleneck = -1
  let worst = 0
  stages.forEach((s, i) => {
    if (i === 0 || s.value == null) return
    const prev = stages[i - 1].value
    if (prev == null) return
    const drop = prev - s.value
    if (drop > worst) { worst = drop; bottleneck = i }
  })
  return (
    <section className="ph-mrv" aria-labelledby="ph-mrv-title" data-testid="mrv-pipeline">
      <header className="ph-mrv__head">
        <h2 id="ph-mrv-title">{title}</h2>
        {note && <p>{note}</p>}
      </header>
      <ol className="ph-mrv__steps" style={{ ['--n' as string]: stages.length }}>
        {stages.map((s, i) => {
          const pct = total && s.value != null ? Math.max(0, Math.min(100, (s.value / total) * 100)) : 0
          const cls = ['ph-mrv__step', i === bottleneck ? 'is-bottleneck' : '', s.value == null ? 'is-unknown' : ''].filter(Boolean).join(' ')
          return (
            <li key={s.key} className={cls}>
              <span className="ph-mrv__k"><i aria-hidden="true">{i + 1}</i>{s.group}</span>
              <b>{s.name}</b>
              {i === bottleneck && <span className="ph-mrv__flag">Điểm nghẽn</span>}
              <span className="ph-mrv__v">
                {s.value == null
                  ? <span className="ph-num" aria-label={unknownLabel}>—</span>
                  : <><span className="ph-num">{s.value}</span>{total != null && <small>/ {total} vụ</small>}</>}
              </span>
              <span className="ph-mrv__bar" aria-hidden="true"><span style={{ width: `${pct}%` }} /></span>
            </li>
          )
        })}
      </ol>
    </section>
  )
}
