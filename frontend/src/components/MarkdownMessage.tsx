import { useState, type ReactNode } from "react";
import { Check, Copy } from "lucide-react";

interface MarkdownMessageProps {
  content: string;
  streaming?: boolean;
}

type BlockNode =
  | { type: "heading"; level: 1 | 2 | 3; text: string }
  | { type: "paragraph"; lines: string[] }
  | { type: "ul"; items: string[] }
  | { type: "ol"; items: string[] }
  | { type: "blockquote"; lines: string[] }
  | { type: "code"; lang: string; code: string };

function isSafeUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /(\*\*[^*\n]+?\*\*|`[^`\n]+?`|\*[^*\n]+?\*|\[[^\]\n]+\]\([^)\s]+\))/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let tokenIdx = 0;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }
    const token = match[0];
    const key = `${keyPrefix}-${tokenIdx++}`;

    if (token.startsWith("**") && token.endsWith("**") && token.length > 4) {
      nodes.push(<strong key={key}>{renderInline(token.slice(2, -2), `${key}-b`)}</strong>);
    } else if (token.startsWith("`") && token.endsWith("`") && token.length > 2) {
      nodes.push(
        <code key={key} className="ws-md-inline-code">
          {token.slice(1, -1)}
        </code>,
      );
    } else if (token.startsWith("*") && token.endsWith("*") && token.length > 2) {
      nodes.push(<em key={key}>{renderInline(token.slice(1, -1), `${key}-i`)}</em>);
    } else if (token.startsWith("[")) {
      const linkMatch = /^\[([^\]\n]+)\]\(([^)\s]+)\)$/.exec(token);
      if (linkMatch && isSafeUrl(linkMatch[2])) {
        nodes.push(
          <a
            key={key}
            href={linkMatch[2]}
            target="_blank"
            rel="noopener noreferrer"
            className="ws-md-link"
          >
            {linkMatch[1]}
          </a>,
        );
      } else {
        nodes.push(token);
      }
    } else {
      nodes.push(token);
    }

    lastIndex = pattern.lastIndex;
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }

  return nodes.length > 0 ? nodes : [text];
}

function parseMarkdownBlocks(raw: string): BlockNode[] {
  const lines = raw.replace(/\r\n/g, "\n").split("\n");
  const blocks: BlockNode[] = [];
  let idx = 0;

  while (idx < lines.length) {
    const line = lines[idx];
    const trimmed = line.trim();

    if (!trimmed) {
      idx += 1;
      continue;
    }

    if (trimmed.startsWith("```")) {
      const lang = trimmed.slice(3).trim();
      const codeLines: string[] = [];
      idx += 1;
      while (idx < lines.length && !lines[idx].trim().startsWith("```")) {
        codeLines.push(lines[idx]);
        idx += 1;
      }
      if (idx < lines.length && lines[idx].trim().startsWith("```")) {
        idx += 1;
      }
      blocks.push({ type: "code", lang, code: codeLines.join("\n") });
      continue;
    }

    const headingMatch = /^(#{1,3})\s+(.+)$/.exec(trimmed);
    if (headingMatch) {
      const level = headingMatch[1].length as 1 | 2 | 3;
      blocks.push({ type: "heading", level, text: headingMatch[2] });
      idx += 1;
      continue;
    }

    if (trimmed.startsWith(">")) {
      const quoteLines: string[] = [];
      while (idx < lines.length && lines[idx].trim().startsWith(">")) {
        quoteLines.push(lines[idx].trim().replace(/^>\s?/, ""));
        idx += 1;
      }
      blocks.push({ type: "blockquote", lines: quoteLines });
      continue;
    }

    if (/^(?:[-*•])\s+/.test(trimmed)) {
      const items: string[] = [];
      while (idx < lines.length && /^(?:[-*•])\s+/.test(lines[idx].trim())) {
        items.push(lines[idx].trim().replace(/^(?:[-*•])\s+/, ""));
        idx += 1;
      }
      blocks.push({ type: "ul", items });
      continue;
    }

    if (/^\d+\.\s+/.test(trimmed)) {
      const items: string[] = [];
      while (idx < lines.length && /^\d+\.\s+/.test(lines[idx].trim())) {
        items.push(lines[idx].trim().replace(/^\d+\.\s+/, ""));
        idx += 1;
      }
      blocks.push({ type: "ol", items });
      continue;
    }

    const paraLines: string[] = [];
    while (
      idx < lines.length &&
      lines[idx].trim() &&
      !lines[idx].trim().startsWith("```") &&
      !/^(#{1,3})\s+/.test(lines[idx].trim()) &&
      !lines[idx].trim().startsWith(">") &&
      !/^(?:[-*•])\s+/.test(lines[idx].trim()) &&
      !/^\d+\.\s+/.test(lines[idx].trim())
    ) {
      paraLines.push(lines[idx]);
      idx += 1;
    }
    if (paraLines.length > 0) {
      blocks.push({ type: "paragraph", lines: paraLines });
    }
  }

  return blocks;
}

function CodeBlock({ lang, code, cursor }: { lang: string; code: string; cursor?: ReactNode }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(code);
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Ignore clipboard failures
    }
  };

  return (
    <div className="ws-md-code-wrap">
      <div className="ws-md-code-head">
        <span>{lang || "代码片段"}</span>
        <button
          type="button"
          className="ws-md-code-copy"
          onClick={() => void handleCopy()}
          aria-label="复制代码"
        >
          {copied ? <Check size={12} /> : <Copy size={12} />}
          <span>{copied ? "已复制" : "复制"}</span>
        </button>
      </div>
      <pre className="ws-md-pre">
        <code>
          {code}
          {cursor}
        </code>
      </pre>
    </div>
  );
}

export function MarkdownMessage({ content, streaming = false }: MarkdownMessageProps) {
  const blocks = parseMarkdownBlocks(content);
  const cursorNode = streaming ? (
    <span className="ws-stream-cursor" aria-hidden="true" />
  ) : null;

  if (blocks.length === 0) {
    return (
      <div className="ws-md">
        {content}
        {cursorNode}
      </div>
    );
  }

  return (
    <div className="ws-md">
      {blocks.map((block, bIdx) => {
        const isLastBlock = bIdx === blocks.length - 1;
        const tailCursor = isLastBlock ? cursorNode : null;

        if (block.type === "heading") {
          const Tag = block.level === 1 ? "h2" : block.level === 2 ? "h3" : "h4";
          return (
            <Tag key={`b-${bIdx}`} className={`ws-md-h${block.level}`}>
              {renderInline(block.text, `h-${bIdx}`)}
              {tailCursor}
            </Tag>
          );
        }

        if (block.type === "code") {
          return (
            <CodeBlock
              key={`b-${bIdx}`}
              lang={block.lang}
              code={block.code}
              cursor={tailCursor}
            />
          );
        }

        if (block.type === "blockquote") {
          return (
            <blockquote key={`b-${bIdx}`} className="ws-md-quote">
              {block.lines.map((line, lIdx) => (
                <p key={`q-${bIdx}-${lIdx}`}>
                  {renderInline(line, `q-${bIdx}-${lIdx}`)}
                  {lIdx === block.lines.length - 1 ? tailCursor : null}
                </p>
              ))}
            </blockquote>
          );
        }

        if (block.type === "ul") {
          return (
            <ul key={`b-${bIdx}`} className="ws-md-list">
              {block.items.map((item, iIdx) => (
                <li key={`ul-${bIdx}-${iIdx}`}>
                  {renderInline(item, `ul-${bIdx}-${iIdx}`)}
                  {iIdx === block.items.length - 1 ? tailCursor : null}
                </li>
              ))}
            </ul>
          );
        }

        if (block.type === "ol") {
          return (
            <ol key={`b-${bIdx}`} className="ws-md-list is-ordered">
              {block.items.map((item, iIdx) => (
                <li key={`ol-${bIdx}-${iIdx}`}>
                  {renderInline(item, `ol-${bIdx}-${iIdx}`)}
                  {iIdx === block.items.length - 1 ? tailCursor : null}
                </li>
              ))}
            </ol>
          );
        }

        return (
          <p key={`b-${bIdx}`} className="ws-md-p">
            {block.lines.map((line, lIdx) => (
              <span key={`p-${bIdx}-${lIdx}`}>
                {renderInline(line, `p-${bIdx}-${lIdx}`)}
                {lIdx < block.lines.length - 1 ? <br /> : null}
              </span>
            ))}
            {tailCursor}
          </p>
        );
      })}
    </div>
  );
}
