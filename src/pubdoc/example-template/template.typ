#set document(title: "[-doc.title-]")
#set page(paper: "a4", margin: 2.5cm, numbering: "1")
#set text(font: "New Computer Modern", size: 11pt)
#set par(justify: true)

#align(center)[
  #text(size: 18pt, weight: "bold")[[-doc.title-]]
[# if doc.date #]
  #v(0.3em)
  #datetime(year: [-doc.date.year-], month: [-doc.date.month-], day: [-doc.date.day-]).display("[day] [month repr:long] [year]")
[# endif #]
]
#v(1em)

[-IMPORTS-]

[-CONTENT-]
