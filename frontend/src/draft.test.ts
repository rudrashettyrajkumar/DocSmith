import assert from "node:assert/strict";
import { test } from "node:test";
import { readableDraft } from "./draft.ts";

const doc = {
  title: 'The "Big" Plan',
  document_type: "Proposal",
  audience: "Leaders",
  assumptions: ["Budget is open"],
  sections: [{ heading: "Overview", paragraphs: ["Line one\nline two — 50% [x], {y}: ok"], bullets: ["C:\\temp"] }],
  facts: ["Start: [date]"],
};
const raw = `Writing now.\n\n${JSON.stringify({ document_json: JSON.stringify(doc) })}\n\nAll done.`;

test("a finished document reads as text", () => {
  assert.equal(
    readableDraft(raw),
    'Writing now.\n\nThe "Big" Plan\n\nAssumptions\n• Budget is open\n\nOverview\n' +
      "Line one\nline two — 50% [x], {y}: ok\n• C:\\temp\n\nKey data points\n• Start: [date]\n\nAll done.",
  );
});

test("no JSON syntax or keys flash up at any point of the stream", () => {
  const envelopeEnd = raw.indexOf('document_json') + 'document_json": "'.length;
  for (let i = envelopeEnd; i <= raw.length; i++) {
    const text = readableDraft(raw.slice(0, i));
    assert.doesNotMatch(text, /document_json|document_type|paragraphs|"title|"head|\[\{|sections/, `after ${i} characters`);
  }
});

test("plain prose is left alone", () => {
  assert.equal(readableDraft('He said "hi" {ok}'), 'He said "hi" {ok}');
});
