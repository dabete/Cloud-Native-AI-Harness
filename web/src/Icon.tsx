const SHAPES = {
  key: "M2 4h4v1h1v2h7v4h-2V9h-1v2H9V9H7v1H6v1H2v-1H1V5h1zM3 6v3h2V6z",
  gear: "M6 2h3v2h2V3h1v1h1v1h-1v2h2v3h-2v2h1v1h-1v1h-1v-1H9v1H6v-1H4v1H3v-1H2v-1h1v-2H1V7h2V5H2V4h1V3h1v1h2zM6 7v3h3V7z",
  bell: "M7 2h2v1h2v1h1v5h1v2H3V9h1V4h1V3h2zM6 12h4v1H9v1H7v-1H6z",
}

/** Only decoration, drawn in whole pixels, so the text beside it says what it means. */
export function Icon({ name }: { name: keyof typeof SHAPES }) {
  return (
    <svg className="icon" viewBox="1 2 13 12" shapeRendering="crispEdges" aria-hidden="true">
      <path fillRule="evenodd" d={SHAPES[name]} />
    </svg>
  )
}
