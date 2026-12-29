"use client";

import CodeMirror from "@uiw/react-codemirror";
import { json } from "@codemirror/lang-json";
import { python, pythonLanguage } from "@codemirror/lang-python";
import { yaml, yamlLanguage } from "@codemirror/lang-yaml";
import { parseMixed } from "@lezer/common";
import { EditorView } from "@codemirror/view";
import { HighlightStyle, LanguageSupport, syntaxHighlighting } from "@codemirror/language";
import { tags } from "@lezer/highlight";

function yamlScalar(input: { read(from: number, to: number): string }, node: { from: number; to: number }): string {
  return input.read(node.from, node.to).trim().replace(/^["']|["']$/g, "");
}

/**
 * Workflow YAML with embedded Python support.
 *
 * A `code: |` block belonging to a `type: python` step is parsed with the
 * Python Lezer parser so keywords, strings, comments and functions get proper
 * syntax highlighting inside the YAML document.
 */
const workflowYamlLanguage = yamlLanguage.configure({
  wrap: parseMixed((node, input) => {
    if (node.name !== "BlockLiteralContent") return null;
    const literal = node.node.parent;
    const pair = literal?.parent;
    if (!literal || !pair || pair.name !== "Pair") return null;
    const keyNode = pair.getChild("Key");
    if (!keyNode || yamlScalar(input, keyNode) !== "code") return null;
    const mapping = pair.parent;
    if (!mapping || mapping.name !== "BlockMapping") return null;
    for (const child of mapping.getChildren("Pair")) {
      const childKey = child.getChild("Key");
      if (!childKey || yamlScalar(input, childKey) !== "type") continue;
      const value = child.lastChild;
      if (value && yamlScalar(input, value) === "python") {
        return { parser: pythonLanguage.parser };
      }
    }
    return null;
  }),
});

const WORKFLOW_SUPPORT = new LanguageSupport(workflowYamlLanguage);
const YAML_SUPPORT = yaml();
const JSON_SUPPORT = json();
const PYTHON_SUPPORT = python();

const wraithHighlight = HighlightStyle.define([
  { tag: [tags.keyword, tags.controlKeyword, tags.definitionKeyword, tags.moduleKeyword, tags.operatorKeyword], color: "#3ed9c6", fontWeight: "500" },
  { tag: [tags.string, tags.special(tags.string), tags.regexp], color: "#e7b35a" },
  { tag: [tags.number, tags.bool, tags.null, tags.atom], color: "#b9d0cb" },
  { tag: [tags.comment, tags.lineComment, tags.blockComment], color: "#819b9c", fontStyle: "italic" },
  { tag: [tags.propertyName, tags.definition(tags.propertyName)], color: "#d5e0dc" },
  { tag: [tags.variableName, tags.definition(tags.variableName)], color: "#d5e0dc" },
  { tag: [tags.function(tags.variableName), tags.standard(tags.variableName)], color: "#8fe9d8" },
  { tag: [tags.className, tags.typeName, tags.definition(tags.typeName)], color: "#e7b35a" },
  { tag: [tags.operator, tags.operatorKeyword], color: "#9fb6b4" },
  { tag: [tags.punctuation, tags.bracket, tags.separator], color: "#8fa9a7" },
  { tag: [tags.meta, tags.annotation], color: "#9fb6b4" },
  { tag: tags.invalid, color: "#f09a92" },
]);

const wraithTheme = EditorView.theme(
  {
    "&": { backgroundColor: "#071013", color: "#d5e0dc", fontSize: "0.86rem" },
    ".cm-content": { caretColor: "#3ed9c6", fontFamily: "IBM Plex Mono, monospace", lineHeight: "1.6" },
    ".cm-gutters": {
      backgroundColor: "#091318",
      color: "#9fb6b4",
      borderRight: "1px solid #1d3036",
    },
    ".cm-activeLine": { backgroundColor: "#0d1c21" },
    ".cm-activeLineGutter": { backgroundColor: "#102329", color: "#9fb6b4" },
    ".cm-selectionBackground, ::selection": { backgroundColor: "#164a4c" },
    ".cm-cursor": { borderLeftColor: "#3ed9c6" },
    ".cm-matchingBracket": { backgroundColor: "rgba(62, 217, 198, 0.24)", color: "#f2f5f2" },
    "&.cm-focused .cm-selectionBackground, .cm-selectionBackground": {
      backgroundColor: "#164a4c",
    },
  },
  { dark: true }
);

function supportFor(language: "workflow" | "yaml" | "json" | "python") {
  if (language === "workflow") return WORKFLOW_SUPPORT;
  if (language === "python") return PYTHON_SUPPORT;
  if (language === "json") return JSON_SUPPORT;
  return YAML_SUPPORT;
}

export function CodeEditor({ value, onChange, language = "yaml", height = "360px", ariaLabel = "Code editor" }: {
  value: string;
  onChange?: (value: string) => void;
  language?: "workflow" | "yaml" | "json" | "python";
  height?: string;
  ariaLabel?: string;
}) {
  return (
    <CodeMirror
      value={value}
      height={height}
      theme={wraithTheme}
      aria-label={ariaLabel}
      extensions={[
        supportFor(language),
        syntaxHighlighting(wraithHighlight),
        EditorView.lineWrapping,
        EditorView.contentAttributes.of({ "aria-label": ariaLabel }),
      ]}
      onChange={(next) => onChange?.(next)}
      basicSetup={{
        lineNumbers: true,
        foldGutter: true,
        highlightActiveLine: true,
        highlightActiveLineGutter: true,
        bracketMatching: true,
        closeBrackets: true,
        autocompletion: true,
      }}
    />
  );
}
