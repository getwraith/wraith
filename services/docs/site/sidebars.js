/** @type {import('@docusaurus/plugin-content-docs').SidebarsConfig} */
const sidebars = {
  docs: [
    "index",
    {
      type: "category",
      label: "Get started",
      items: ["setup", "mcp", "team-and-access"],
    },
    {
      type: "category",
      label: "Using Wraith",
      items: ["extracting-fields", "workflow-language", "delivery", "entities"],
    },
    {
      type: "category",
      label: "Reference",
      items: ["agent-guide", "architecture"],
    },
  ],
};

module.exports = sidebars;
