'use client'
import { useId } from 'react'
import type { Contest } from './model'

/** Draw posters locally. A feed never controls an image request, SVG markup, or CSS. */
const themes = [
  ['STUDIO', 'DESIGN', '#ebe8ff', '#653acc', '#ff675d', '#ffce38', '#151429'],
  ['VOICE', 'SPEECH', '#122146', '#8875ff', '#ff8b51', '#ffe4aa', '#ffffff'],
  ['MODEL', 'MATH LAB', '#0860e8', '#71d6ff', '#adf597', '#defcff', '#fff'],
  ['GREEN', 'CAMPUS', '#e2f6d3', '#147a62', '#8dd83d', '#f3ba33', '#103d32'],
  ['PIXEL', 'CINEMA', '#23183d', '#f87ba0', '#7a56ef', '#fce36c', '#fff'],
  ['CODE', 'RUNTIME', '#071926', '#0cd9c0', '#2863ff', '#def53a', '#fff'],
  ['ATOM', 'SCIENCE', '#ffebda', '#e23d53', '#905cd8', '#ffad16', '#421e4e'],
  ['ROBO', 'CIRCUIT', '#221168', '#554aff', '#4edce4', '#c7fdfa', '#fff'],
  ['IDEA', 'START UP', '#163862', '#0d8aff', '#20d8a8', '#e8f56d', '#fff'],
  ['READ', 'STORIES', '#feecbf', '#cb4837', '#1e4886', '#f6a622', '#45222e'],
] as const

function themeIndex(contest: Contest) {
  const patterns = [
    /视觉|设计征集|摄影|美术|艺术|文创/,
    /演讲|英语|辩论|翻译/,
    /模型|数学|建模|统计|数据分析/,
    /节能|低碳|环境|农业/,
    /电影|短片|视频|影像/,
    /程序|代码|编程|算法|人工智能|软件|AI\b|计算机/i,
    /科学|物理|化学|实验|研究|医学/,
    /智能车|电子|机器人|机械/,
    /创业|营销|经济|金融/,
    /阅读|读书|写作|文学/,
  ]
  for (const text of [contest.title, contest.tags.join(' ')]) {
    const index = patterns.findIndex(re => re.test(text))
    if (index >= 0) return index
  }
  return Array.from(contest.id).reduce((n, c) => (n * 31 + c.charCodeAt(0)) % themes.length, 0)
}

const ticks = Array.from({ length: 12 }, (_, i) => i)
export function Cover({ contest }: { contest: Contest }) {
  const id = 'sv-cover-' + useId().replace(/[^a-z0-9]/gi, '')
  const index = themeIndex(contest)
  const [title, caption, bg, ink, accent, light, fg] = themes[index]
  const grad = 'url(#' + id + ')'
  let motif
  switch (index) {
    case 0:
      motif = (
        <g transform="rotate(-16 95 128)">
          <path d="M-18 100H81V198H-18Z" fill={ink} />
          <path d="M81 100A49 49 0 0 1 179 100Z" fill={light} />
          <path d="M81 100h98v98H81z" fill={accent} />
          <path d="M81 100A98 98 0 0 1-17 198v-98Z" fill={light} />
          <circle cx="81" cy="100" r="41" fill={grad} />
          <circle cx="81" cy="100" r="14" fill={bg} />
          <circle cx="130" cy="149" r="37" fill={ink} />
          {ticks.map(i => (
            <path
              key={i}
              d="M130 115v68"
              transform={'rotate(' + i * 15 + ' 130 149)'}
              stroke={bg}
              strokeWidth={1.4}
            />
          ))}
        </g>
      )
      break
    case 1:
      motif = (
        <g>
          {ticks.map(i => (
            <path
              key={i}
              d={'M' + (30 + i * 12) + ' 81v' + (24 + 28 * Math.cos(i * 1.5))}
              stroke={ink}
              opacity=".45"
              strokeWidth="5"
              strokeLinecap="round"
            />
          ))}
          <g transform="rotate(-18 99 109)">
            <path d="M99 125v41M76 166h46" stroke={accent} strokeWidth="9" strokeLinecap="round" />
            <path
              d="M56 98v5a43 43 0 0 0 86 0v-5"
              stroke={light}
              strokeWidth="7"
              fill="none"
              strokeLinecap="round"
            />
            <rect x="68" y="48" rx="31" width="62" height="82" fill={grad} />
            {ticks.slice(0, 4).map(i => (
              <path
                key={i}
                d={'M72 ' + (77 + i * 9) + 'h15m24 0h15'}
                stroke={bg}
                strokeWidth={3}
                strokeLinecap="round"
              />
            ))}
          </g>
        </g>
      )
      break
    case 2:
      motif = (
        <g>
          {ticks.map(i => (
            <path
              key={i}
              d={
                'M-20 ' +
                (94 + i * 5) +
                ' Q35 ' +
                (33 + i * 12) +
                ' 91 ' +
                (108 + i * 4) +
                ' T218 ' +
                (68 + i * 7)
              }
              fill="none"
              stroke={light}
              strokeWidth="1.2"
            />
          ))}
          <ellipse
            cx="113"
            cy="98"
            rx="85"
            ry="38"
            transform="rotate(-31 113 98)"
            fill="none"
            stroke={accent}
            strokeWidth={2}
          />
          <circle cx="113" cy="98" r="33" fill={grad} />
          <circle cx="52" cy="151" r="9" fill={accent} />
          <circle cx="173" cy="43" r="6" fill={light} />
        </g>
      )
      break
    case 3:
      motif = (
        <g>
          <circle cx="151" cy="72" r="34" fill={light} />
          <path d="M0 175Q37 105 118 127T210 111V213H0Z" fill={accent} />
          <path d="M0 129Q59 177 118 149T210 157V213H0Z" fill={ink} />
          <path
            d="M94 136Q36 132 44 68Q92 63 94 136 M97 118Q98 49 162 37Q162 103 97 118"
            fill={grad}
          />
          <path
            d="M93 172V129Q93 89 136 62M93 134L62 88"
            stroke={bg}
            strokeWidth="3.5"
            strokeLinecap="round"
            fill="none"
          />
        </g>
      )
      break
    case 4:
      motif = (
        <g transform="rotate(-13 105 112)">
          <rect x="37" y="81" rx="7" width="124" height="85" fill={grad} />
          <path d="M37 81L46 57L167 32L162 55Z" fill={light} />
          {ticks.slice(0, 4).map(i => (
            <path
              key={i}
              transform={'translate(' + i * 29 + ' ' + -i * 6 + ')'}
              d="M51 56L62 54L71 73L60 76Z"
              fill={bg}
            />
          ))}
          <path d="M42 95H158" stroke={bg} strokeWidth="16" strokeDasharray="15 13" />
          <path d="M87 110L119 133L87 153Z" fill={light} />
        </g>
      )
      break
    case 5:
      motif = (
        <g>
          {ticks.map(i => (
            <path
              key={i}
              d={'M0 ' + (51 + i * 12) + 'H200M' + (24 + i * 14) + ' 40V200'}
              stroke={ink}
              opacity=".16"
              fill="none"
            />
          ))}
          <g transform="skewY(-9) translate(0 14)">
            <rect x="36" y="65" width="138" height="88" rx="9" fill={accent} />
            <rect
              x="24"
              y="56"
              width="138"
              height="88"
              rx="9"
              fill={bg}
              stroke={ink}
              strokeWidth={3}
            />
            <path d="M24 78H162" stroke={ink} strokeWidth="2" />
            {[0, 1, 2].map(i => (
              <circle key={i} cx={38 + i * 10} cy="67" r="3" fill={light} />
            ))}
            <path
              d="M67 94L48 111L67 128M119 94L138 111L119 128M101 89L84 133"
              stroke={light}
              strokeWidth="8"
              fill="none"
            />
          </g>
        </g>
      )
      break
    case 6:
      motif = (
        <g>
          {[0, 60, 120].map((rotation, i) => (
            <g key={rotation} transform={'rotate(' + rotation + ' 105 111)'}>
              <ellipse
                cx="105"
                cy="111"
                rx="83"
                ry="28"
                stroke={i === 0 ? ink : accent}
                fill="none"
                strokeWidth="2.5"
              />
              <circle cx="188" cy="111" r="8" fill={i === 0 ? ink : accent} />
            </g>
          ))}
          <circle cx="105" cy="111" r="28" fill={grad} />
        </g>
      )
      break
    case 7:
      motif = (
        <g transform="rotate(8 101 103)">
          <path d="M100 38V69M33 101H12M167 101H195" stroke={accent} strokeWidth="8" fill="none" />
          <circle cx="100" cy="38" r="9" fill={light} />
          <rect x="33" y="56" width="134" height="96" rx="34" fill={grad} />
          <rect x="47" y="70" width="106" height="64" rx="21" fill={bg} />
          <path
            d="M68 100L77 93L86 100M116 100L125 93L134 100"
            stroke={light}
            strokeWidth="7"
            fill="none"
            strokeLinecap="round"
          />
          <path d="M87 114Q100 124 113 114" stroke={accent} strokeWidth="4" fill="none" />
          <path d="M53 184Q100 119 147 184" fill={ink} />
        </g>
      )
      break
    case 8:
      motif = (
        <g>
          {[0, 1, 2, 3].map(i => (
            <rect
              key={i}
              x={32 + i * 36}
              y={141 - 22 * i}
              width="28"
              height={51 + i * 22}
              fill={i % 2 === 0 ? ink : accent}
            />
          ))}
          <path
            d="M30 122L79 86L105 92L164 40M126 40H164V75"
            fill="none"
            stroke={light}
            strokeWidth="8"
            strokeLinecap="round"
          />
        </g>
      )
      break
    default:
      motif = (
        <g transform="rotate(-11 117 120)">
          {[0, 1, 2].map(i => (
            <g key={i} transform={'translate(' + i * 7 + ' ' + -i * 34 + ')'}>
              <rect x="26" y="137" width="124" height="34" fill={i === 1 ? ink : accent} rx="4" />
              <path d="M145 143H53a11 11 0 0 0 0 22h92Z" fill="#fff9e7" />
              <path d="M134 151H64" stroke={light} strokeWidth="2" />
            </g>
          ))}
          <path d="M120 76h16v40l-8-6-8 6Z" fill={ink} />
        </g>
      )
  }
  return (
    <svg
      viewBox="0 0 200 200"
      width="100%"
      aria-hidden="true"
      focusable="false"
      style={{ display: 'block', aspectRatio: '1/1' }}
    >
      <defs>
        <linearGradient id={id} x1="10%" y1="10%" x2="80%" y2="90%">
          <stop stopColor={light} />
          <stop offset=".4" stopColor={accent} />
          <stop offset="1" stopColor={ink} />
        </linearGradient>
      </defs>
      <rect width="200" height="200" fill={bg} />
      <text
        x="186"
        y="24"
        fill={fg}
        textAnchor="end"
        opacity=".88"
        fontSize="10.5"
        fontFamily="monospace"
        fontWeight="700"
        letterSpacing="1"
      >
        {caption}
      </text>
      {motif}
      <rect x="0" y="173" width="200" height="27" fill={bg} />
      <text
        x="12"
        y="193"
        fill={fg}
        fontSize="20"
        fontWeight="900"
        fontFamily="system-ui,sans-serif"
        letterSpacing="2"
      >
        {title}
      </text>
      <g stroke={fg} strokeWidth="2" opacity=".66">
        {ticks.slice(0, 6).map(i => (
          <path key={i} d={'M' + (158 + i * 5) + ' 191l6-12'} />
        ))}
      </g>
    </svg>
  )
}
