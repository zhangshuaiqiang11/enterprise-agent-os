function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function sanitizeUrl(raw: string): string | null {
  const trimmed = raw.trim();
  if (
    trimmed.startsWith("https://") ||
    trimmed.startsWith("http://") ||
    trimmed.startsWith("/")
  ) {
    return trimmed;
  }
  return null;
}

function renderInline(escaped: string): string {
  const codeTokens: string[] = [];
  // 先保护行内代码，避免内部星号/下划线被误解析
  let text = escaped.replace(/`([^`\n]+)`/g, (_match, code: string) => {
    const idx = codeTokens.length;
    codeTokens.push(`<code class="md-inline-code">${code}</code>`);
    return `\u0000CODE${idx}\u0000`;
  });

  // 安全链接 [label](url)
  text = text.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (full, label: string, url: string) => {
    const safe = sanitizeUrl(url);
    if (!safe) return full;
    return `<a class="md-link" href="${safe}" target="_blank" rel="noopener noreferrer">${label}</a>`;
  });

  // 兼容模型偶发输出 "**文本 **" 这类闭合星号前带空格的粗体
  text = text.replace(/\*\*(.+?)\*\*/g, (_match, content: string) => {
    const trimmed = content.trim();
    if (!trimmed) return _match;
    return `<strong>${trimmed}</strong>`;
  });

  // 简单斜体 *text*
  text = text.replace(/(^|[^*])\*([^*\n]+?)\*(?!\*)/g, (_match, prefix: string, content: string) => {
    const trimmed = content.trim();
    if (!trimmed) return _match;
    return `${prefix}<em>${trimmed}</em>`;
  });

  // 还原行内代码
  text = text.replace(/\u0000CODE(\d+)\u0000/g, (_match, idx: string) => {
    return codeTokens[Number(idx)] ?? "";
  });

  return text;
}

export function renderMarkdownSafe(source: string): string {
  if (!source) return "";
  const normalized = source.replace(/\r\n?/g, "\n");
  const lines = normalized.split("\n");
  const out: string[] = [];

  let i = 0;
  while (i < lines.length) {
    const line = lines[i] ?? "";

    // 围栏代码块 ```lang ... ```
    const fence = line.match(/^```([\w-]*)\s*$/);
    if (fence) {
      const lang = fence[1] ? escapeHtml(fence[1]) : "";
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !(lines[i] ?? "").match(/^```\s*$/)) {
        codeLines.push(escapeHtml(lines[i] ?? ""));
        i += 1;
      }
      if (i < lines.length) i += 1;
      const cls = lang ? ` class="language-${lang}"` : "";
      out.push(`<pre class="md-code-block"><code${cls}>${codeLines.join("\n")}</code></pre>`);
      continue;
    }

    // 空行
    if (!line.trim()) {
      i += 1;
      continue;
    }

    // 标题 # ~ ####
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      const level = heading[1].length;
      const content = renderInline(escapeHtml(heading[2]));
      out.push(`<h${level} class="md-heading">${content}</h${level}>`);
      i += 1;
      continue;
    }

    // 引用 > ...
    if (/^>\s?/.test(line)) {
      const quoteLines: string[] = [];
      while (i < lines.length && /^>\s?/.test(lines[i] ?? "")) {
        quoteLines.push(renderInline(escapeHtml((lines[i] ?? "").replace(/^>\s?/, ""))));
        i += 1;
      }
      out.push(`<blockquote class="md-quote">${quoteLines.join("<br>")}</blockquote>`);
      continue;
    }

    // 无序列表 - / *
    if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i] ?? "")) {
        items.push(
          `<li>${renderInline(escapeHtml((lines[i] ?? "").replace(/^\s*[-*]\s+/, "")))}</li>`
        );
        i += 1;
      }
      out.push(`<ul class="md-list">${items.join("")}</ul>`);
      continue;
    }

    // 有序列表 1. ...
    if (/^\s*\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i] ?? "")) {
        items.push(
          `<li>${renderInline(escapeHtml((lines[i] ?? "").replace(/^\s*\d+\.\s+/, "")))}</li>`
        );
        i += 1;
      }
      out.push(`<ol class="md-list">${items.join("")}</ol>`);
      continue;
    }

    // 普通段落（连续非空且非块级起始行）
    const paraLines: string[] = [];
    while (
      i < lines.length &&
      (lines[i] ?? "").trim() &&
      !(lines[i] ?? "").match(/^```/) &&
      !(lines[i] ?? "").match(/^#{1,4}\s+/) &&
      !(lines[i] ?? "").match(/^>\s?/) &&
      !(lines[i] ?? "").match(/^\s*[-*]\s+/) &&
      !(lines[i] ?? "").match(/^\s*\d+\.\s+/)
    ) {
      paraLines.push(renderInline(escapeHtml(lines[i] ?? "")));
      i += 1;
    }
    out.push(`<p class="md-p">${paraLines.join("<br>")}</p>`);
  }

  return out.join("");
}
