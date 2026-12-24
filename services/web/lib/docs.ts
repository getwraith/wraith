const DEFAULT_DOCS_URL = "https://getwraith.github.io/wraith-website";
const configuredDocsUrl = process.env.NEXT_PUBLIC_DOCS_URL;
export const DOCS_URL = (configuredDocsUrl || DEFAULT_DOCS_URL).replace(/\/$/, "");

export function docsHref(path = "") {
  const clean = path.replace(/^\/+/, "");
  return clean ? `${DOCS_URL}/docs/${clean}` : `${DOCS_URL}/docs/`;
}
