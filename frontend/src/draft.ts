/** Turns the raw model stream into readable text while it is still arriving.
 *
 * The stream is prose mixed with the arguments of save_word_document:
 * {"document_json": "<the document as JSON, escaped into a string>"}. */

const ENVELOPE = /\{\s*"document_json"\s*:\s*"/;

/** Undo one level of JSON string escaping; tolerates a cut-off end. */
const unescape = (text: string) =>
  text.replace(/\\(?:u([0-9a-fA-F]{4})|(.)|$)/gs, (_match, code?: string, char?: string) => {
    if (code) return String.fromCharCode(parseInt(code, 16));
    return char === "n" ? "\n" : char === "t" ? "  " : char === "r" ? "" : char ?? "";
  });

/** The document's strings in order, without the JSON around them. */
function documentText(json: string): string {
  let out = "";
  let key = "";
  let end = 0;
  const open: string[] = []; // brackets around the current position
  for (const match of json.matchAll(/"((?:[^"\\]|\\.)*)(?:"|\\?$)/gs)) {
    const between = json.slice(end, match.index);
    end = match.index + match[0].length;
    for (const char of between) {
      if (char === "{" || char === "[") open.push(char);
      else if (char === "}" || char === "]") open.pop();
    }
    const text = unescape(match[1]);
    if (open[open.length - 1] === "{" && !between.trimEnd().endsWith(":")) {
      key = text; // possibly cut off, but then nothing follows it yet
      if (key === "assumptions") out += "\n\nAssumptions";
      else if (key === "facts") out += "\n\nKey data points";
    } else if (key === "bullets" || key === "assumptions" || key === "facts") out += `\n• ${text}`;
    else if (key === "title" || key === "heading") out += `\n\n${text}`;
    else if (key === "paragraphs") out += `\n${text}`;
  }
  return out.trim();
}

export function readableDraft(raw: string): string {
  const parts: string[] = [];
  let rest = raw;
  for (let match = ENVELOPE.exec(rest); match; match = ENVELOPE.exec(rest)) {
    parts.push(rest.slice(0, match.index).trim());
    rest = rest.slice(match.index + match[0].length);
    const inner = /^(?:[^"\\]|\\.)*/s.exec(rest)![0]; // up to the closing quote
    const document = unescape(inner);
    // some models wrap the JSON in a markdown fence, others send plain text
    parts.push(/^\s*(```(json)?\s*)?\{/.test(document) ? documentText(document) : document.trim());
    rest = rest.slice(inner.length).replace(/^\\?"?\s*\}?/, "");
  }
  return [...parts, rest.trim()].filter(Boolean).join("\n\n");
}
