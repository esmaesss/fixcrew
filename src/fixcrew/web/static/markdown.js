// A small Markdown renderer. Everything is escaped first, so model text can never become HTML.

export const escape = (text) =>
  String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

const CITE = /\[([\w@./()-]+\.\w+):(\d+)(?:-(\d+))?\](?!\()/g;

const cite = (_, path, start, end) =>
  `<button type="button" class="cite" data-path="${path}" data-start="${start}" data-end="${end || start}">${path}:${start}${end ? "-" + end : ""}</button>`;

export function inline(text) {
  const code = [];
  const keep = (html) => `\u0000${code.push(html) - 1}\u0000`;
  return escape(text)
    .replace(/\u0000/g, "")
    .replace(/`([^`]+)`/g, (_, c) => keep(`<code>${c}</code>`))
    .replace(CITE, (...m) => keep(cite(...m)))
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) =>
      keep(`<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`))
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[\s(])\*([^*\s][^*]*)\*(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>")
    .replace(/\u0000(\d+)\u0000/g, (_, n) => code[n]);
}

const LIST = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

function list(lines) {
  // Build nested lists from the indentation.
  let html = "";
  const open = [];
  for (const line of lines) {
    const item = line.match(LIST);
    if (!item) {
      html += " " + inline(line.trim());
      continue;
    }
    const depth = item[1].length;
    const tag = /\d/.test(item[2]) ? "ol" : "ul";
    while (open.length > 1 && open.at(-1).depth > depth) html += `</li></${open.pop().tag}>`;
    if (!open.length || depth > open.at(-1).depth + 1) {
      const start = tag === "ol" ? ` start="${parseInt(item[2])}"` : "";
      html += `<${tag}${start}><li>`;
      open.push({ depth, tag });
    } else html += "</li><li>";
    html += inline(item[3]);
  }
  while (open.length) html += `</li></${open.pop().tag}>`;
  return html;
}

const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => inline(c.trim()));

export function markdown(source) {
  const lines = source.replace(/\r/g, "").split("\n");
  let html = "";
  for (let i = 0; i < lines.length; ) {
    const line = lines[i];
    if (/^\s*```/.test(line)) {
      const body = [];
      while (++i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i]);
      i++;
      html += `<pre><code>${escape(body.join("\n"))}</code></pre>`;
    } else if (/^#{1,6}\s/.test(line)) {
      const level = Math.min(4, line.match(/^#+/)[0].length + 1);
      html += `<h${level}>${inline(line.replace(/^#+\s*/, ""))}</h${level}>`;
      i++;
    } else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
      html += "<hr>";
      i++;
    } else if (/^\s*\|/.test(line) && /^\s*\|?[\s:|-]+$/.test(lines[i + 1] || "") && /-/.test(lines[i + 1])) {
      const head = cells(line);
      i += 2;
      let body = "";
      while (i < lines.length && /^\s*\|/.test(lines[i]))
        body += `<tr>${cells(lines[i++]).map((c) => `<td>${c}</td>`).join("")}</tr>`;
      html += `<div class="table"><table><thead><tr>${head.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>`;
    } else if (LIST.test(line)) {
      const block = [];
      while (i < lines.length && (LIST.test(lines[i]) || /^\s{2,}\S/.test(lines[i])) && !/^\s*```/.test(lines[i]))
        block.push(lines[i++]);
      html += list(block);
    } else if (/^\s*>/.test(line)) {
      const block = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) block.push(lines[i++].replace(/^\s*>\s?/, ""));
      html += `<blockquote>${markdown(block.join("\n"))}</blockquote>`;
    } else if (!line.trim()) i++;
    else {
      const block = [line];
      while (++i < lines.length && lines[i].trim() && !/^(\s*```|#{1,6}\s|\s*>|\s*\|)/.test(lines[i]) && !LIST.test(lines[i]))
        block.push(lines[i]);
      html += `<p>${inline(block.join("\n"))}</p>`;
    }
  }
  return html;
}
