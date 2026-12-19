// A train crossing the plains, drawn in layers from the distant hills forward.
export function Scenery() {
  return (
    <svg className="scene" viewBox="0 0 800 224" aria-hidden="true">
      <defs>
        <linearGradient id="mist">
          <stop stopColor="#e6efec" />
          <stop offset=".44" stopColor="#e6efec" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="sky" x2="0" y2="1">
          <stop stopColor="#c8dfdf" />
          <stop offset=".72" stopColor="#fff2d6" />
        </linearGradient>
        <g id="pine">
          <rect x="-9" y="40" width="18" height="300" />
          <path d="M0 0l-6 17 3 -1 -6 13 4 -1 -7 15h24L5 28l4 1 -6 -13 3 1Z" />
        </g>
        <g id="mast" stroke="#416465" fill="none">
          <path strokeWidth="4" d="M0 0V153" />
          <path d="M0 10L78 38H0L50 16M64 38v8h16M0 5H-15v8" />
        </g>
      </defs>
      <path fill="url(#sky)" d="M0 0H800V224H0Z" />
      <circle cx="385" cy="80" r="39" fill="#ffdb96" />
      <path
        fill="#aecaca"
        d="M0 136Q83 95 160 114T330 100Q365 85 440 112L570 56Q595 46 641 70L800 20V224H0Z"
      />
      <path fill="#86acae" d="M0 155L180 111Q235 95 285 125T452 130L640 90L800 52V224H0Z" />
      <path fill="#dae5dc" d="M0 145Q300 170 515 121T800 110V224H0Z" />
      {[0, 1, 2].map((layer) => (
        <g key={layer} fill={['#90b1a8', '#618d86', '#295955'][layer]}>
          {Array.from({ length: 90 }, (_, i) => {
            const x = i * 10,
              s = (0.3 + Math.abs(Math.cos(i * 45 + layer)) * 0.8) * (1 + layer * 0.23)
            const y = 165 + layer * 21 - 32 * Math.cos(i / 9) - Math.max(0, x - 575) * 0.39
            return (
              <use key={i} href="#pine" transform={`translate(${x} ${y - s * 38}) scale(${s})`} />
            )
          })}
        </g>
      ))}
      <path
        d="M240 69q7 -3 11 3 2 -7 10 -7m20 -18q6 -3 10 2 3 -6 9 -6m-26 42q5 -2 8 2 3 -5 8 -5"
        fill="none"
        stroke="#47646a"
        strokeWidth="1.8"
      />
      <path fill="#183b40" d="M0 190L800 167V224H0Z" />
      {[0.38, 0.54, 0.74, 1].map((s) => (
        <use
          key={s}
          href="#mast"
          transform={`translate(${170 + s * s * 528} ${176 - s * 154}) scale(${s})`}
        />
      ))}
      <path
        d="M210 139Q370 89 498 84Q637 74 770 68L800 66M211 121Q390 68 459 66Q590 61 698 29L800 16"
        fill="none"
        stroke="#416465"
      />
      <g fill="#bd5038">
        {Array.from({ length: 5 }, (_, i) => {
          const s = 0.74 ** i
          return (
            <g key={i} transform={`translate(${175 + 435 * s} ${179 - 5 * s}) scale(${s})`}>
              <path fill="#172e36" d="M-113 -43H0V0H-113Z" />
              <path d="M-112 -48L-2 -64V-10L-112 -7Z" />
              <path fill="#e8d7bc" d="M-112 -24L-2 -32V-15L-112 -11Z" />
              <path fill="#71858a" d="M-112 -48L-107 -53L0 -71V-62Z" />
              {Array.from({ length: 8 }, (_, j) => (
                <rect
                  key={j}
                  x={-103 + j * 12}
                  y={-39 - j * 1.4}
                  width="9"
                  height={13 + j * 0.55}
                  rx="1"
                  fill="#183742"
                />
              ))}
            </g>
          )
        })}
      </g>
      <g transform="translate(610 174)">
        <path d="M12 -72l30 -20 -25 -6h28" fill="none" stroke="#263b43" strokeWidth="3" />
        <path fill="#203640" d="M-4 -65L92 -80H161L174 -9L168 2H-4Z" />
        <path fill="#d7cbb4" d="M0 -64L91 -76V-15L0 -10Z" />
        <path fill="#fff1d6" d="M91 -76H163L170 -51V-15H91Z" />
        <path fill="#c54d32" d="M0 -31L91 -41H170V-30H91L0 -23Z" />
        <path
          fill="#284551"
          d="M96 -69H126V-48H96ZM132 -69H160L165 -48H132Z M73 -65L86 -67V-47L73 -45Z"
        />
        {[5, 22, 39].map((x) => (
          <path key={x} d={`M${x} -56l13 -2v17l-13 2Z`} fill="#506065" />
        ))}
        <path d="M0 -64L9 -71L94 -84H154L164 -76H91Z" fill="#536469" />
        {[104, 155].map((x) => (
          <circle key={x} cx={x} cy="-23" r="5" fill="#fff3ad" stroke="#604c35" strokeWidth="2" />
        ))}
        <path stroke="#849398" strokeWidth="4" d="M99 -9h62M15 -6h21M57 -6h22" />
      </g>
      <path d="M90 194L800 177M140 197L800 184" stroke="#abb6a5" strokeWidth="2" />
      <path fill="#35665f" d="M0 165Q220 165 390 212L800 190V224H0Z" />
      <path fill="url(#mist)" d="M0 0H800V224H0Z" />
    </svg>
  )
}
