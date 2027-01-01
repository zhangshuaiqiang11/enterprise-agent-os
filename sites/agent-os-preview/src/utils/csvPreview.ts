// Read quoted fields and embedded newlines without interpreting cell content as HTML.
export function csvRows(text: string): string[][] {
  const rows: string[][] = []
  let row: string[] = [], cell = '', quoted = false
  const field = () => { if (row.length < 100) row.push(cell); cell = '' }
  const line = () => { field(); rows.push(row); row = [] }
  for (let i=0; i<text.length && rows.length<1000; i++) {
    const c=text[i]
    if (c==='"') {
      if (quoted && text[i+1]==='"') { cell+='"'; i++ }
      else if (quoted || !cell) quoted=!quoted
      else cell+=c
    } else if (!quoted && c===',') field()
    else if (!quoted && (c==='\n' || c==='\r')) {
      if (c==='\r' && text[i+1]==='\n') i++
      line()
    } else cell+=c
  }
  if (rows.length<1000 && (cell || row.length)) line()
  return rows
}
