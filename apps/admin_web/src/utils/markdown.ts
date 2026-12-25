import DOMPurify from "dompurify";
import MarkdownIt from "markdown-it";
import markdownItCjkFriendly from "markdown-it-cjk-friendly";

// 模型输出按 Markdown 解析，原始 HTML 作为文本显示。
const markdown = new MarkdownIt({
  html: false,
  breaks: true,
  linkify: true,
}).use(markdownItCjkFriendly);

export function renderMarkdownSafe(source: string): string {
  if (!source) return "";

  // 禁止模型输出自动加载远程图片，避免向第三方泄露会话访问情况。
  return DOMPurify.sanitize(markdown.render(source), {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ["img", "style", "iframe", "form", "input", "button"],
  });
}
