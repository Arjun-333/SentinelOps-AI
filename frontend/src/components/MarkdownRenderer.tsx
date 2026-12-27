import type { ReactNode } from "react";
import { ChevronRight } from "lucide-react";
import { cn } from "@/lib/utils";

function renderInline(text: string): ReactNode[] {
  const tokens = text.split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g);
  return tokens.map((token, idx) => {
    if (token.startsWith("`") && token.endsWith("`") && token.length > 2) {
      return (
        <code
          key={idx}
          className="px-1 py-0.5 rounded bg-white/[0.06] border border-white/[0.08] text-cyber-green text-[11px]"
        >
          {token.slice(1, -1)}
        </code>
      );
    }
    if (token.startsWith("**") && token.endsWith("**") && token.length > 4) {
      return (
        <strong key={idx} className="text-white font-semibold">
          {token.slice(2, -2)}
        </strong>
      );
    }
    if (token.startsWith("*") && token.endsWith("*") && token.length > 2) {
      return (
        <em key={idx} className="italic text-gray-200">
          {token.slice(1, -1)}
        </em>
      );
    }
    return <span key={idx}>{token}</span>;
  });
}

export function MarkdownRenderer({ content }: { content: string }) {
  const lines = content.split("\n");
  const blocks: ReactNode[] = [];

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];

    // Fenced code blocks
    if (line.trim().startsWith("```")) {
      const lang = line.trim().slice(3).trim() || "text";
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i++;
      }
      i++; // skip closing fence
      blocks.push(
        <div
          key={`code-${i}`}
          className="my-2 rounded-xl overflow-hidden border border-white/[0.08] bg-black/85"
        >
          <div className="px-3 py-1 bg-white/[0.03] border-b border-white/[0.06] text-[9px] uppercase tracking-widest text-gray-400">
            {lang}
          </div>
          <pre className="p-3 overflow-x-auto text-[11px] leading-relaxed text-gray-200 font-mono">
            <code>{codeLines.join("\n")}</code>
          </pre>
        </div>
      );
      continue;
    }

    // Horizontal rule
    if (/^---+$/.test(line.trim())) {
      blocks.push(<hr key={`hr-${i}`} className="border-white/[0.06] my-2" />);
      i++;
      continue;
    }

    // Table blocks
    if (line.trim().startsWith("|")) {
      const tableLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        tableLines.push(lines[i]);
        i++;
      }
      const rows = tableLines
        .filter((r) => r.trim().replace(/[|:\-\s]/g, "").length > 0)
        .map((r) =>
          r
            .split("|")
            .map((c) => c.trim())
            .filter(Boolean)
        );
      if (rows.length > 0) {
        const [header, ...body] = rows;
        blocks.push(
          <div key={`table-${i}`} className="my-2 overflow-x-auto rounded-lg border border-white/[0.06]">
            <table className="w-full text-left font-mono text-[11px]">
              <thead className="bg-white/[0.04] text-white">
                <tr>
                  {header.map((cell, ci) => (
                    <th key={ci} className="px-2.5 py-1.5 border-b border-white/[0.06] font-bold">
                      {renderInline(cell)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {body.map((row, ri) => (
                  <tr key={ri} className="border-b border-white/[0.03] last:border-none">
                    {row.map((cell, ci) => (
                      <td
                        key={ci}
                        className={cn(
                          "px-2.5 py-1.5 text-gray-300",
                          cell.includes("CRITICAL") && "text-cyber-red font-bold",
                          cell.includes("HIGH") && !cell.includes("CRITICAL") && "text-cyber-amber font-bold"
                        )}
                      >
                        {renderInline(cell)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
      }
      continue;
    }

    if (line.startsWith("# ")) {
      blocks.push(
        <h1 key={`h1-${i}`} className="text-base font-bold text-white tracking-wide border-b border-white/[0.06] pb-1.5 mt-2">
          {renderInline(line.slice(2))}
        </h1>
      );
    } else if (line.startsWith("## ")) {
      blocks.push(
        <h2 key={`h2-${i}`} className="text-sm font-bold text-cyber-green mt-3 flex items-center gap-1.5">
          <ChevronRight className="h-3.5 w-3.5 flex-shrink-0" />
          <span>{renderInline(line.slice(3))}</span>
        </h2>
      );
    } else if (line.startsWith("### ")) {
      blocks.push(
        <h3 key={`h3-${i}`} className="text-[12.5px] font-bold text-cyber-green mt-2.5 opacity-90">
          {renderInline(line.slice(4))}
        </h3>
      );
    } else if (/^\s*[-*]\s+/.test(line)) {
      blocks.push(
        <li
          key={`li-${i}`}
          className="list-none pl-4 relative before:content-['-'] before:absolute before:left-1 before:text-cyber-green text-[12px] text-gray-300 leading-relaxed"
        >
          {renderInline(line.replace(/^\s*[-*]\s+/, ""))}
        </li>
      );
    } else if (/^\s*\d+\.\s+/.test(line)) {
      const match = line.match(/^\s*(\d+\.)\s+(.*)$/);
      blocks.push(
        <div key={`ol-${i}`} className="pl-1 flex gap-2 text-[12px] text-gray-300 leading-relaxed">
          <span className="text-cyber-green font-bold flex-shrink-0">{match?.[1]}</span>
          <span>{renderInline(match?.[2] || line)}</span>
        </div>
      );
    } else if (line.trim() === "") {
      blocks.push(<div key={`sp-${i}`} className="h-1" />);
    } else {
      blocks.push(
        <p key={`p-${i}`} className="text-[12px] text-gray-300 leading-relaxed">
          {renderInline(line)}
        </p>
      );
    }
    i++;
  }

  return <div className="flex flex-col gap-1.5 select-text">{blocks}</div>;
}
