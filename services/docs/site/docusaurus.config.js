// @ts-check
const { themes: prismThemes } = require("prism-react-renderer");

/** @type {import('@docusaurus/types').Config} */
const config = {
  title: "Wraith",
  tagline: "See without a trace.",
  favicon: "img/logo-wraith.webp",
  url: process.env.DOCS_PUBLIC_URL || "http://localhost:3001",
  baseUrl: process.env.DOCS_BASE_URL || "/",
  onBrokenLinks: "warn",
  markdown: {
    mermaid: true,
    hooks: {
      onBrokenMarkdownLinks: "warn",
    },
  },
  i18n: {
    defaultLocale: "en",
    locales: ["en"],
  },
  themes: ["@docusaurus/theme-mermaid"],
  presets: [
    [
      "classic",
      {
        docs: {
          path: "../content",
          routeBasePath: "docs",
          sidebarPath: "./sidebars.js",
          breadcrumbs: true,
          exclude: ["coding-practices.md", "staying-undetectable.md", "scraping-matrix.md"],
        },
        blog: false,
        theme: {
          customCss: "./src/css/custom.css",
        },
      },
    ],
  ],
  themeConfig: {
    colorMode: {
      defaultMode: "dark",
      disableSwitch: true,
      respectPrefersColorScheme: false,
    },
    navbar: {
      title: "Wraith",
      logo: {
        alt: "",
        src: "img/logo-wraith.webp",
        srcDark: "img/logo-wraith.webp",
        width: 32,
        height: 32,
      },
      items: [
        { to: "/docs/", label: "Quick start", position: "left" },
        { to: "/docs/mcp", label: "Connect agent", position: "left" },
        { to: "/docs/extracting-fields", label: "Recipes", position: "left" },
        { to: "/docs/workflow-language", label: "Workflows", position: "left" },
        { to: "/docs/architecture", label: "Architecture", position: "left" },
      ],
    },
    footer: {
      style: "dark",
      links: [
        {
          title: "Get started",
          items: [
            { label: "Quick start", to: "/docs/" },
            { label: "Connect an agent", to: "/docs/mcp" },
            { label: "Team, SSO & access", to: "/docs/team-and-access" },
          ],
        },
        {
          title: "Using Wraith",
          items: [
            { label: "Recipes & fields", to: "/docs/extracting-fields" },
            { label: "Workflows & jobs", to: "/docs/workflow-language" },
            { label: "Data model", to: "/docs/entities" },
          ],
        },
        {
          title: "Reference",
          items: [
            { label: "Agent reference", to: "/docs/agent-guide" },
            { label: "Architecture", to: "/docs/architecture" },
          ],
        },
      ],
      copyright: `Wraith — See without a trace.`,
    },
    prism: {
      theme: prismThemes.oneDark,
      darkTheme: prismThemes.oneDark,
      additionalLanguages: ["bash", "json", "toml", "yaml", "python", "go", "sql"],
    },
  },
};

module.exports = config;
