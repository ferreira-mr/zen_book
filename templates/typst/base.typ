// =============================================================================
// BookForge Core: templates/typst/base.typ
// Reusable editorial typography macros (Screen, Print A4, Kindle, and EPUB)
// =============================================================================

#let font-serif = ("Palatino Linotype", "Book Antiqua", "Georgia", "Libertinus Serif", "serif")
#let font-sans = ("Segoe UI", "Candara", "Optima", "Calibri", "sans-serif")
#let font-mono = ("Consolas", "Cascadia Code", "Courier New", "monospace")

// Editorial color palette
#let cor-bordo = rgb("#7A2424")
#let cor-bordo-escuro = rgb("#5E1919")
#let cor-bordo-claro = rgb("#F5EBEB")
#let cor-azul = rgb("#1D4ED8")
#let cor-azul-claro = rgb("#EFF6FF")
#let cor-texto = rgb("#1C1C1C")
#let cor-creme = rgb("#FAF8F5")
#let cor-cinza = rgb("#666666")
#let cor-cinza-claro = rgb("#F3F4F6")

// Helper: detect current build target
#let bf-target() = sys.inputs.at("target", default: "screen")
#let bf-is-kindle() = bf-target() == "kindle"
#let bf-is-print() = bf-target() == "print"
#let bf-is-epub() = bf-target() == "epub"

// Original book page anchor
#let book-page(num, section: "") = [
  #metadata((book_page: num, section: section)) #label("p-" + str(num))
]

// Part opening banner
#let part-banner(num, title, fill-color: auto) = {
  let bg = if fill-color == auto {
    if bf-is-kindle() { rgb("#111111") } else if bf-is-print() { rgb("#222222") } else { cor-bordo }
  } else {
    fill-color
  }
  v(1.4em)
  align(center)[
    #block(
      fill: bg,
      inset: (x: 1.6em, y: 0.7em),
      radius: 2pt,
      width: 100%,
      [
        #text(
          size: if bf-is-kindle() { 11.5pt } else { 13.5pt },
          font: font-sans,
          weight: "bold",
          fill: white,
          tracking: 0.12em,
        )[
          #upper(str(num) + " – " + str(title))
        ]
      ],
    )
  ]
  v(0.9em)
}

// Chapter header
#let chapter-header(title, book-page-num: none, stroke-color: auto) = {
  let accent = if stroke-color == auto {
    if bf-is-kindle() { black } else if bf-is-print() { rgb("#111111") } else { cor-bordo }
  } else {
    stroke-color
  }
  v(1.2em)
  block(
    width: 100%,
    stroke: (bottom: 1.5pt + accent),
    inset: (bottom: 0.4em),
    grid(
      columns: (1fr, auto),
      align: (left + bottom, right + bottom),
      text(
        size: if bf-is-kindle() { 12pt } else { 13pt },
        font: font-sans,
        weight: "bold",
        fill: accent,
        tracking: 0.08em,
      )[#upper(title)],
      if book-page-num != none [
        #box(
          fill: accent,
          inset: (x: 7pt, y: 3pt),
          radius: 2pt,
          text(size: 10pt, font: font-sans, weight: "bold", fill: white)[#book-page-num],
        )
      ],
    ),
  )
  v(0.8em)
}

// Numbered section heading
#let sec(num, title, color: auto) = {
  let accent = if color == auto {
    if bf-is-kindle() { black } else if bf-is-print() { rgb("#111111") } else { cor-bordo }
  } else {
    color
  }
  v(1em)
  grid(
    columns: (auto, 1fr),
    gutter: 7pt,
    align: (top, top),
    box(
      fill: accent,
      inset: (x: 6pt, y: 2pt),
      radius: 2pt,
      text(size: 9.5pt, font: font-sans, weight: "bold", fill: white)[#num],
    ),
    text(size: if bf-is-kindle() { 10.5pt } else { 11pt }, font: font-sans, weight: "bold", fill: accent)[#title],
  )
  v(0.4em)
}

// Numbered subsection heading
#let subsec(num, title, color: auto) = {
  let accent = if color == auto {
    if bf-is-kindle() { black } else if bf-is-print() { rgb("#222222") } else { cor-bordo-escuro }
  } else {
    color
  }
  v(0.8em)
  text(size: 10pt, font: font-sans, weight: "bold", fill: accent)[#num #title]
  v(0.3em)
}

// Highlight / feature box (never injects artificial prefixes when title is empty)
#let feature-box(title: "", body, color: auto) = {
  let accent = if color == auto {
    if bf-is-kindle() { black } else if bf-is-print() { rgb("#333333") } else { cor-azul }
  } else {
    color
  }
  let bg = if bf-is-kindle() {
    rgb("#F5F5F5")
  } else if bf-is-print() {
    rgb("#F7F7F7")
  } else {
    accent.lighten(92%)
  }
  let border = if bf-is-kindle() { rgb("#222222") } else { accent.lighten(60%) }
  v(0.6em)
  block(
    fill: bg,
    stroke: (left: 3.5pt + accent, rest: 0.5pt + border),
    inset: if bf-is-kindle() { 7pt } else { 9pt },
    radius: (right: 2pt),
    width: 100%,
    breakable: true,
    [
      #if title != "" [
        #text(size: 10pt, font: font-sans, weight: "bold", fill: accent)[#title]
        #v(3pt)
      ]
      #text(size: if bf-is-kindle() { 10pt } else { 9.8pt }, font: font-serif)[#body]
    ],
  )
  v(0.6em)
}

// Figure helper
#let book-fig(img-path, caption: "", width: 90%) = {
  align(center)[
    #v(4pt)
    #image(img-path, width: width)
    #if caption != "" [
      #v(4pt)
      #text(size: 9pt, font: font-sans, fill: if bf-is-kindle() { rgb("#222222") } else { cor-cinza })[#caption]
    ]
    #v(6pt)
  ]
}
