const BOOKS: [x: number, width: number, height: number, cloth: string][] = [
  [1, 3, 14, "red"], [4, 5, 21, "blue"], [9, 4, 20, "cream"], [13, 3, 19, "gold"], [16, 5, 18, "rust"],
  [22, 4, 17, "green"], [26, 3, 16, "plum"], [29, 4, 15, "red"], [33, 4, 14, "blue"], [37, 3, 21, "cream"],
  [42, 5, 20, "gold"], [47, 4, 19, "rust"],
]

/** Only decoration: a shelf of books with a lamp, drawn in whole pixels. */
export function Bookshelf() {
  return (
    <svg className="shelf" viewBox="0 0 76 28" shapeRendering="crispEdges" aria-hidden="true">
      <rect className="dark" width="76" height="28" />
      {BOOKS.map(([x, width, height, cloth]) => (
        <g key={x}>
          <rect className={cloth} x={x} y={25 - height} width={width} height={height} />
          <rect className="shine" x={x} y={25 - height} width="1" height={height} />
          <rect className="cream" x={x} y={28 - height} width={width} height="1" />
        </g>
      ))}
      <path className="glow" d="M54 6h20v19H54zM58 4h12v21H58z" />
      <path className="lamp" d="M61 7h6v2h1v2h1v3H59v-3h1V9h1z" />
      <path className="board" d="M63 14h2v8h2v3h-6v-3h2zM0 25h76v3H0z" />
    </svg>
  )
}
