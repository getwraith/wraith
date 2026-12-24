const configuredDocsUrl = process.env.NEXT_PUBLIC_DOCS_URL;
export const DOCS_URL = (configuredDocsUrl === undefined ? "http://localhost:3001" : configuredDocsUrl).replace(/\/$/, "");

export function docsHref(path = "") {
  const clean = path.replace(/^\/+/, "");
  return clean ? `${DOCS_URL}/docs/${clean}` : `${DOCS_URL}/docs/`;
}
