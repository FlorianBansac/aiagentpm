// Readable rendering for repository Markdown. Source text is escaped before formatting, so raw HTML stays inert.

const LIST = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const FENCE = /^ {0,3}(`{3,}|~{3,})\s*([\w-]*)/;
const HEADING = /^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const RULE = /^ {0,3}([-*_])(\s*\1){2,}\s*$/;
const QUOTE = /^ {0,3}>/;
const TABLE_RULE = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

function escape(value) {
  return String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}
function unescape(value) {
  return value.replaceAll("&lt;", "<").replaceAll("&gt;", ">").replaceAll("&quot;", '"').replaceAll("&#39;", "'").replaceAll("&amp;", "&");
}
function safeUrl(url) {
  try {
    const value = new URL(url);
    return ["http:", "https:", "mailto:"].includes(value.protocol) && !value.username && !value.password ? value.href : "";
  } catch { return ""; }
}
let fileAttrs = null;
function link(label, url) {
  const href = safeUrl(unescape(url));
  if (href) return `<a href="${escape(href)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
  const attrs = fileAttrs && !/^[a-z][\w+.-]*:|^#/i.test(unescape(url)) ? fileAttrs(unescape(url)) : "";
  return attrs ? `<button type="button" class="md-file" data-action="preview" ${attrs}>${label}</button>` :
    `<span class="md-link" title="${url}">${label}</span>`;
}

function inline(source) {
  const codes = [];
  let html = escape(source.replaceAll("\u0000", "").replace(/`([^`]+)`/g, (_, code) => `\u0000${codes.push(code) - 1}\u0000`));
  html = html
    .replace(/!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;.*?&quot;)?\)/g, (_, alt) => alt ? `<span class="md-image">[${alt}]</span>` : "")
    .replace(/\[([^\]]+)\]\(([^)\s]+)(?:\s+&quot;.*?&quot;)?\)/g, (_, label, url) => link(label, url))
    .replace(/&lt;((?:https?|mailto):[^\s&]+)&gt;/g, (_, url) => link(url, url))
    .replace(/(^|[\s(])(https?:\/\/[^\s<]+[^\s<.,;:!?)])/g, (_, lead, url) => lead + link(url, url))
    .replace(/&lt;br\s*\/?&gt;/gi, "<br>")
    .replace(/\*\*(?=\S)(.+?)\*\*|__(?=\S)(.+?)__/g, (_, a, b) => `<strong>${a ?? b}</strong>`)
    .replace(/(^|[^*\w])\*(?=\S)([^*]+?)\*(?!\w)/g, "$1<em>$2</em>")
    .replace(/(^|[^\w])_(?=\S)([^_]+?)_(?!\w)/g, "$1<em>$2</em>")
    .replace(/~~(?=\S)(.+?)~~/g, "<del>$1</del>");
  return html.replace(/\u0000(\d+)\u0000/g, (_, index) => `<code>${escape(codes[index])}</code>`);
}
function joinLines(lines) {
  return lines.map((line, index) => {
    const hard = index < lines.length - 1 && (/ {2,}$/.test(line) || /\\$/.test(line));
    return inline(line.trim().replace(/\\$/, "")) + (hard ? "<br>" : "");
  }).join("\n");
}

function isTable(lines, index) {
  return lines[index].includes("|") && index + 1 < lines.length && lines[index + 1].includes("-") && TABLE_RULE.test(lines[index + 1]);
}
function cells(line) {
  return line.trim().replace(/^\|/, "").replace(/(?<!\\)\|$/, "").split(/(?<!\\)\|/).map(cell => cell.trim().replaceAll("\\|", "|"));
}
function startsBlock(lines, index) {
  const line = lines[index];
  return FENCE.test(line) || HEADING.test(line) || RULE.test(line) || QUOTE.test(line) || LIST.test(line) || isTable(lines, index);
}

function table(lines, start) {
  const aligns = cells(lines[start + 1]).map(cell => cell.endsWith(":") ? (cell.startsWith(":") ? "center" : "right") : cell.startsWith(":") ? "left" : "");
  const row = (line, tag) => `<tr>${cells(line).map((cell, column) =>
    `<${tag}${aligns[column] ? ` class="md-${aligns[column]}"` : ""}>${inline(cell)}</${tag}>`).join("")}</tr>`;
  let index = start + 2;
  const body = [];
  while (index < lines.length && lines[index].trim() && lines[index].includes("|")) body.push(row(lines[index++], "td"));
  return [`<div class="md-table"><table><thead>${row(lines[start], "th")}</thead><tbody>${body.join("")}</tbody></table></div>`, index];
}

function list(lines, start) {
  const [, lead, marker] = lines[start].match(LIST);
  const indent = lead.length;
  const ordered = /\d/.test(marker);
  const items = [];
  let index = start;
  let loose = false;
  while (index < lines.length) {
    const line = lines[index];
    const item = line.match(LIST);
    if (item && item[1].length === indent && /\d/.test(item[2]) === ordered) {
      items.push([item[3]]);
      index++;
    } else if (!line.trim()) {
      const next = lines.findIndex((candidate, position) => position > index && candidate.trim());
      if (next < 0) break;
      const nextItem = lines[next].match(LIST);
      if (lines[next].match(/^\s*/)[0].length > indent || nextItem && nextItem[1].length === indent && /\d/.test(nextItem[2]) === ordered) {
        loose = true;
        items.at(-1).push("");
        index = next;
      } else break;
    } else if (line.match(/^\s*/)[0].length > indent) {
      items.at(-1).push(line.slice(Math.min(line.match(/^\s*/)[0].length, indent + 2)));
      index++;
    } else if (!item && !startsBlock(lines, index)) {
      items.at(-1).push(line.trim());
      index++;
    } else break;
  }
  const tag = ordered ? "ol" : "ul";
  const first = ordered ? parseInt(marker, 10) : 1;
  const html = items.map(lines => {
    const check = lines[0].match(/^\[( |x|X)\]\s+(.*)$/);
    if (check) lines = [check[2], ...lines.slice(1)];
    let body = blocks(lines);
    if (!loose) body = body.replace(/^<p>([\s\S]*?)<\/p>/, "$1");
    return `<li${check ? ' class="md-task"' : ""}>${check ? `<span class="md-check" aria-hidden="true">${check[1] === " " ? "☐" : "☑"}</span> ` : ""}${body}</li>`;
  }).join("");
  return [`<${tag}${first !== 1 ? ` start="${first}"` : ""}>${html}</${tag}>`, index];
}

function blocks(lines) {
  const out = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    let match;
    if (!line.trim()) {
      index++;
    } else if ((match = line.match(FENCE))) {
      const [, fence, language] = match;
      const body = [];
      index++;
      while (index < lines.length && !lines[index].trimStart().startsWith(fence)) body.push(lines[index++]);
      index++;
      const code = `<pre><code>${escape(body.join("\n"))}</code></pre>`;
      out.push(language === "aiagentpm" ? `<details class="md-record"><summary>aiagent.pm record</summary>${code}</details>` : code);
    } else if ((match = line.match(HEADING))) {
      out.push(`<h${match[1].length}>${inline(match[2])}</h${match[1].length}>`);
      index++;
    } else if (RULE.test(line)) {
      out.push("<hr>");
      index++;
    } else if (QUOTE.test(line)) {
      const body = [];
      while (index < lines.length && (QUOTE.test(lines[index]) || lines[index].trim() && !startsBlock(lines, index) && body.length)) {
        body.push(lines[index++].replace(/^ {0,3}> ?/, ""));
      }
      out.push(`<blockquote>${blocks(body)}</blockquote>`);
    } else if (isTable(lines, index)) {
      const [html, next] = table(lines, index);
      out.push(html);
      index = next;
    } else if (LIST.test(line)) {
      const [html, next] = list(lines, index);
      out.push(html);
      index = next;
    } else {
      const paragraph = [line];
      index++;
      let heading = 0;
      while (index < lines.length && lines[index].trim()) {
        if (/^ {0,3}=+\s*$/.test(lines[index])) { heading = 1; index++; break; }
        if (/^ {0,3}-+\s*$/.test(lines[index])) { heading = 2; index++; break; }
        if (startsBlock(lines, index)) break;
        paragraph.push(lines[index++]);
      }
      out.push(heading ? `<h${heading}>${joinLines(paragraph)}</h${heading}>` : `<p>${joinLines(paragraph)}</p>`);
    }
  }
  return out.join("\n");
}

// fileLink(target) returns button attributes that open a relative repository link, or "" to show it as text.
export function renderMarkdown(source, fileLink = null) {
  fileAttrs = fileLink;
  try { return render(source); } finally { fileAttrs = null; }
}
function render(source) {
  const lines = String(source).replace(/\r\n?/g, "\n").split("\n");
  let front = "";
  if (lines[0]?.trim() === "---") {
    const end = lines.findIndex((line, index) => index > 0 && /^(---|\.\.\.)\s*$/.test(line));
    if (end > 0) {
      front = `<details class="md-record"><summary>File properties</summary><pre><code>${escape(lines.slice(1, end).join("\n"))}</code></pre></details>`;
      lines.splice(0, end + 1);
    }
  }
  return front + blocks(lines);
}
