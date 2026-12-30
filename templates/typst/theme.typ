// =============================================================================
// BookForge Core: templates/typst/theme.typ
// Unified multi-target Typst theme controlled via sys.inputs.target:
//   - "screen" : 185x260mm, warm cream #FAF8F5, 11pt, CLEAN_PAGE_CHROME
//   - "print"  : A4 (210x297mm), pure white, binding gutter, 10.5pt, CLEAN_PAGE_CHROME
//   - "kindle" : 105x140mm, pure white E-Ink high contrast, 10.5pt fluid, CLEAN_PAGE_CHROME
//   - "epub"   : semantic HTML export (no page layout rules)
// =============================================================================

#import "base.typ": *

#let bookforge-theme(doc, title: "", author: "", target: auto) = {
  let t = if target == auto { bf-target() } else { target }

  if t == "epub" {
    set text(lang: "pt", region: "BR")
    doc
  } else if t == "print" {
    set page(
      paper: "a4",
      fill: white,
      margin: (top: 25mm, bottom: 25mm, inside: 25mm, outside: 20mm),
      header: none,
      footer: context {
        let p = counter(page).get().first()
        align(right)[#text(size: 9pt, font: font-sans, fill: black)[#p]]
      },
    )
    set text(font: font-serif, size: 10.5pt, fill: black, lang: "pt", region: "BR")
    set par(justify: true, leading: 0.65em, spacing: 0.7em, first-line-indent: 1.25em)
    show link: set text(fill: black)
    doc
  } else if t == "kindle" {
    set page(
      width: 105mm,
      height: 140mm,
      fill: white,
      margin: (top: 9mm, bottom: 9mm, left: 8mm, right: 8mm),
      header: none,
      footer: context {
        let p = counter(page).get().first()
        align(right)[#text(size: 8pt, font: font-sans, fill: rgb("#333333"))[#p]]
      },
    )
    set text(font: font-serif, size: 10.5pt, fill: black, lang: "pt", region: "BR")
    set par(justify: true, leading: 0.65em, spacing: 0.8em, first-line-indent: 1.2em)
    show link: set text(fill: black)
    doc
  } else {
    // Default: "screen" (185x260mm comfortable digital edition)
    set page(
      width: 185mm,
      height: 260mm,
      fill: cor-creme,
      margin: (top: 22mm, bottom: 22mm, left: 22mm, right: 22mm),
      header: none,
      footer: context {
        let p = counter(page).get().first()
        align(right)[#text(size: 9pt, font: font-sans, fill: cor-cinza)[#p]]
      },
    )
    set text(font: font-serif, size: 11pt, fill: cor-texto, lang: "pt", region: "BR")
    set par(justify: true, leading: 0.72em, spacing: 0.8em)
    show link: set text(fill: cor-azul)
    doc
  }
}
