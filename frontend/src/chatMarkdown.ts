export function renderChatMarkdown(value: string) {
  const escaped = String(value || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
  const inline = (line: string) => line
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noreferrer">$1</a>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
  const lines = escaped.split('\n')
  const html: string[] = []
  let codeLines: string[] = []
  let inCode = false
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index]
    if (line.trim().startsWith('```')) {
      if (inCode) {
        html.push(`<pre class="ecom-md-code"><code>${codeLines.join('\n')}</code></pre>`)
        codeLines = []
        inCode = false
      } else {
        inCode = true
      }
      continue
    }
    if (inCode) {
      codeLines.push(line)
      continue
    }
    if (
      line.includes('|')
      && index + 1 < lines.length
      && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(lines[index + 1])
    ) {
      const cells = (row: string) => row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((cell) => cell.trim())
      const headers = cells(line)
      const rows: string[][] = []
      index += 2
      while (index < lines.length && lines[index].includes('|') && lines[index].trim()) {
        rows.push(cells(lines[index]))
        index += 1
      }
      index -= 1
      html.push(
        `<div class="ecom-md-table"><table><thead><tr>${headers.map((cell) => `<th>${inline(cell)}</th>`).join('')}</tr></thead>`
        + `<tbody>${rows.map((row) => `<tr>${row.map((cell) => `<td>${inline(cell)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`,
      )
      continue
    }
    const heading = line.match(/^#{1,4}\s+(.+)$/)
    if (heading) {
      html.push(`<div class="ecom-md-heading">${inline(heading[1])}</div>`)
      continue
    }
    const item = line.match(/^\s*[-*]\s+(.+)$/)
    if (item) {
      html.push(`<div class="ecom-md-item"><span>•</span><span>${inline(item[1])}</span></div>`)
      continue
    }
    const numbered = line.match(/^\s*(\d+)\.\s+(.+)$/)
    if (numbered) {
      html.push(`<div class="ecom-md-item"><span>${numbered[1]}.</span><span>${inline(numbered[2])}</span></div>`)
      continue
    }
    const quote = line.match(/^&gt;\s?(.*)$/)
    if (quote) {
      html.push(`<div class="ecom-md-quote">${inline(quote[1])}</div>`)
      continue
    }
    html.push(line ? `<div>${inline(line)}</div>` : '<div class="ecom-md-gap"></div>')
  }
  if (inCode && codeLines.length) {
    html.push(`<pre class="ecom-md-code"><code>${codeLines.join('\n')}</code></pre>`)
  }
  return html.join('')
}
