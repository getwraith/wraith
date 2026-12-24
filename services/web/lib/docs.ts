export const DOCS_URL = (process.env.NEXT_PUBLIC_DOCS_URL || "http://localhost:3001").replace(/\/$/, "");

export function docsHref(path = "") {
  const clean = path.replace(/^\/+/, "");
  return clean ? `${DOCS_URL}/docs/${clean}` : `${DOCS_URL}/docs/`;
}
