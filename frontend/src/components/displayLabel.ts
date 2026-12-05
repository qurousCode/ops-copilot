/** Present seeded fixture labels cleanly without changing API data. */
export function displayLabel(value: string): string {
  return value
    .replace(/\bDemo\s+City\b/gi, 'Bengaluru')
    .replace(/^\s*(?:\[(?:DEMO|SAMPLE|TEST|PLACEHOLDER|EXAMPLE)\]\s*|(?:DEMO|SAMPLE|TEST|PLACEHOLDER|EXAMPLE)(?:\s+|$))/i, '')
    .trim()
}
