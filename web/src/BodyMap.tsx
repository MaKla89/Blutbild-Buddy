import type { Area, AreaState } from './api'
import { useWords } from './i18n'
import type { Texts } from './texts.en'
import { areaColor } from './values'

// Weight is a home series, not a body-map area.
export type AreaId = Exclude<keyof Texts['areas'], 'weight'>

/** Where the line to the name starts. */
const PLACES: Record<AreaId, [x: number, y: number]> = {
  lipids: [184, 420], sugar: [172, 255], thyroid: [170, 102], liver: [135, 225],
  kidneys: [194, 288], blood: [198, 400], immunity: [198, 224], urine: [168, 330],
  heart: [175, 172], vitamins: [214, 300], hormones: [192, 257], clotting: [184, 400],
  digestion: [181, 296], breathing: [198, 190],
}
/** These lie across the whole body and would cover the others. */
const LARGE = ['lipids', 'blood']

export function BodyMap(props: {
  areas: Map<string, Area>
  active: string | null
  onPick?: (area: AreaId) => void
  onPoint?: (area: AreaId | null) => void
}) {
  const { t } = useWords()
  const { active, onPick, onPoint } = props
  const state = (area: string): AreaState => props.areas.get(area)?.status ?? 'no_data'
  const color = (area: AreaId) => areaColor(state(area))
  const organ = (area: AreaId) => ({
    opacity:
      area === active ? 1
      : area === 'clotting' ? 0
      : LARGE.includes(area) ? 0.2
      : state(area) === 'partial' ? 0.35
      : color(area) === 'var(--none)' ? 0.45 : 0.6,
    onClick: () => onPick?.(area),
    onMouseEnter: () => onPoint?.(area),
    onMouseLeave: () => onPoint?.(null),
    pointerEvents: area === 'clotting' ? ('none' as const) : undefined,
    className: onPick && 'cursor-pointer transition-opacity duration-150',
  })
  const whole = active === 'vitamins'
  const line = active && active in PLACES ? (active as AreaId) : null
  const [x, y] = line ? PLACES[line] : [0, 0]
  return (
    // The list beside it says the same, so screen readers skip the drawing.
    <div aria-hidden="true" className="@container">
    {/* The body is in the middle. Its label may stand beside the drawing, where there is room for it. */}
    <svg viewBox="30 6 260 660" className={`mx-auto block w-full overflow-visible ${onPick ? 'max-h-[720px] max-md:max-h-[470px]' : 'max-h-[640px]'}`}>
      <defs>
      <g id="half">
      <path d="M203 119 C226 121 233 145 236 175 C239 205 247 232 251 264 C255 296 259 320 261 344 L244 347 C237 318 227 292 222 264 C216 236 208 206 200 182 Z">
      </path>
      <ellipse cx="254" cy="360" rx="11" ry="20" transform="rotate(-7 254 360)">
      </ellipse>
      <path d="M158 335 C163 400 166 440 167 474 C164 512 169 562 173 622 L193 622 C199 572 206 522 201 482 C205 432 219 385 217 322 Z">
      </path>
      <path d="M173 614 L193 614 C196 630 206 640 203 648 C197 653 179 653 173 647 Z">
      </path>
      </g>
      <g id="sil">
      <ellipse cx="160" cy="52" rx="27" ry="34">
      </ellipse>
      <path d="M146 74 L174 74 C173 96 178 104 194 111 C212 116 224 124 222 150 C220 180 208 210 207 250 C207 285 218 305 217 345 L103 345 C102 305 113 285 113 250 C112 210 100 180 98 150 C96 124 108 116 126 111 C142 104 147 96 146 74 Z">
      </path>
      <use href="#half">
      </use>
      <use href="#half" transform="translate(320 0) scale(-1 1)">
      </use>
      </g>
      </defs>
      <use href="#sil" fill={whole ? color('vitamins') : 'var(--edge)'} stroke={whole ? color('vitamins') : 'var(--edge)'} strokeWidth={whole ? 7 : 3} strokeLinejoin="round">
      </use>
      <use href="#sil" fill="var(--body)" onClick={() => onPick?.('vitamins')} className={onPick && 'cursor-pointer'}>
      </use>
      <g {...organ('breathing')} fill={color('breathing')} stroke="var(--body)" strokeWidth="2">
      <path d="M150 132 C132 128 118 152 116 196 C128 204 144 202 151 194 Z">
      </path>
      <path d="M182 134 C196 138 203 162 204 196 C198 202 188 203 181 200 C192 191 200 178 198 163 C197 151 192 144 183 143 Z">
      </path>
      </g>
      <g {...organ('lipids')} fill="none" stroke={color('lipids')} strokeWidth="4.5" strokeLinecap="round" strokeLinejoin="round">
      <path d="M160 150 L160 318 C160 332 185 335 187 360 L184 470 L183 605">
      </path>
      <path d="M160 318 C160 332 135 335 133 360 L136 470 L137 605">
      </path>
      <path d="M160 150 C160 126 196 124 212 136 C224 160 228 210 238 262 L250 335">
      </path>
      <path d="M160 150 C160 126 124 124 108 136 C96 160 92 210 82 262 L70 335">
      </path>
      <path d="M152 134 L151 62">
      </path>
      <path d="M168 134 L169 62">
      </path>
      </g>
      <g {...organ('blood')} fill={color('blood')} stroke="var(--body)" strokeWidth="2">
      <path d="M196 354 C190 345 202 340 206 347 C214 346 214 357 206 360 L196 446 C205 452 199 462 191 457 C183 462 177 452 186 446 Z">
      </path>
      <path d="M124 354 C130 345 118 340 114 347 C106 346 106 357 114 360 L124 446 C115 452 121 462 129 457 C137 462 143 452 134 446 Z">
      </path>
      </g>
      <g {...organ('kidneys')} fill={color('kidneys')} stroke="var(--body)" strokeWidth="2">
      <path d="M136 268 C122 262 115 278 118 294 C121 309 136 312 139 300 C141 292 133 288 135 281 C137 276 141 272 136 268 Z">
      </path>
      <path d="M184 268 C198 262 205 278 202 294 C199 309 184 312 181 300 C179 292 187 288 185 281 C183 276 179 272 184 268 Z">
      </path>
      </g>
      <g {...organ('sugar')} fill={color('sugar')} stroke="var(--body)" strokeWidth="2">
      <path d="M140 252 C136 266 146 274 154 266 C164 258 182 262 196 248 C200 242 192 240 186 243 C172 250 146 240 140 252 Z">
      </path>
      </g>
      <g {...organ('liver')} fill={color('liver')} stroke="var(--body)" strokeWidth="2">
      <path d="M116 212 C130 198 160 200 184 208 C188 218 168 224 156 232 C146 242 130 256 119 248 C113 240 113 222 116 212 Z">
      </path>
      </g>
      <g {...organ('immunity')} fill={color('immunity')} stroke="var(--body)" strokeWidth="2">
      <path d="M194 210 C205 210 206 226 201 236 C195 242 188 234 190 224 C191 218 189 212 194 210 Z">
      </path>
      <circle cx="205" cy="158" r="5">
      </circle>
      <circle cx="210" cy="171" r="4.5">
      </circle>
      <circle cx="115" cy="158" r="5">
      </circle>
      <circle cx="110" cy="171" r="4.5">
      </circle>
      <circle cx="130" cy="336" r="5">
      </circle>
      <circle cx="190" cy="336" r="5">
      </circle>
      </g>
      <g {...organ('heart')} fill={color('heart')} stroke="var(--body)" strokeWidth="2">
      <path d="M166 156 C172 146 192 148 193 164 C194 180 184 192 175 197 C162 190 150 178 152 164 C153 154 162 150 166 156 Z">
      </path>
      <path d="M164 156 C160 140 176 134 180 148" fill="none" stroke={color('heart')} strokeWidth="5" strokeLinecap="round">
      </path>
      </g>
      <g {...organ('thyroid')} fill={color('thyroid')} stroke="var(--body)" strokeWidth="1.5">
      <path d="M158 103 C152 88 144 92 146 104 C147 113 155 114 160 108 C165 114 173 113 174 104 C176 92 168 88 162 103 Z">
      </path>
      </g>
      <g {...organ('digestion')} fill="none" stroke={color('digestion')} strokeWidth="7" strokeLinecap="round" strokeLinejoin="round">
      <path d="M139 310 L139 290 C139 281 145 279 160 281 C175 279 181 281 181 290 L181 303 C181 311 170 309 163 309">
      </path>
      </g>
      <g {...organ('urine')} fill={color('urine')} stroke="var(--body)" strokeWidth="2">
      <path d="M144 322 C146 311 174 311 176 322 C177 336 169 345 160 345 C151 345 143 336 144 322 Z">
      </path>
      </g>
      <g {...organ('hormones')} fill={color('hormones')} stroke="var(--body)" strokeWidth="1.5">
      <path d="M121 262 C124 251 136 252 140 262 C133 259 127 260 121 262 Z">
      </path>
      <path d="M199 262 C196 251 184 252 180 262 C187 259 193 260 199 262 Z">
      </path>
      <circle cx="160" cy="56" r="6">
      </circle>
      </g>
      <g {...organ('clotting')} fill="none" stroke={color('clotting')} strokeWidth="4" strokeLinecap="round" strokeDasharray="1 8">
      <path d="M160 200 L160 318 C160 332 185 335 187 360 L184 470 L183 605">
      </path>
      <path d="M160 318 C160 332 135 335 133 360 L136 470 L137 605">
      </path>
      <path d="M160 200 L160 150 C160 126 196 124 212 136 C224 160 228 210 238 262 L250 335">
      </path>
      <path d="M160 150 C160 126 124 124 108 136 C96 160 92 210 82 262 L70 335">
      </path>
      </g>
      {line && onPick && (
        <g pointerEvents="none" className="hidden @min-[36rem]:block">
          <path d={`M${x} ${y}L272 ${Math.max(y - 20, 60)}H290`} fill="none" stroke="var(--fg)" strokeWidth="1.5" />
          <circle cx={x} cy={y} r="3.5" fill="var(--fg)" stroke="var(--bg)" strokeWidth="1.5" />
          <text x="296" y={Math.max(y - 20, 60) + 2} fontSize="17" fontWeight="600" fill="var(--fg)">
            {t.areasShort[line]}
          </text>
          <text x="296" y={Math.max(y - 20, 60) + 21} fontSize="15" fill="var(--f2)">
            {t.areaStates[state(line)]}
          </text>
        </g>
      )}
    </svg>
    {onPick && (
      <p className="mt-3 min-h-11 text-center max-md:hidden @min-[36rem]:hidden">
        {line && (
          <>
            <span className="block font-semibold">{t.areasShort[line]}</span>
            <span className="block text-[13px] text-quiet">{t.areaStates[state(line)]}</span>
          </>
        )}
      </p>
    )}
    </div>
  )
}
