export const DEFAULT_WORKFLOW = `version: 1
inputs:
  max_items: 25

steps:
  - id: dedupe
    type: dedupe
    by: [url, title]

  - id: min_length
    type: filter
    when: "{{ item.content | length >= 120 }}"

  - id: cap
    type: limit
    max: "{{ inputs.max_items }}"
`;

export const DEFAULT_RECIPE = `{
  "steps": [{"action": "goto", "url": "/"}],
  "extract": {
    "item": "article",
    "fields": {
      "title": "h2",
      "url": "a@href",
      "content": "p",
      "date": "time@datetime"
    },
    "follow": false,
    "max_items": 50
  }
}`;
