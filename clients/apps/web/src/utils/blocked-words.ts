// Source of truth: server/polar/organization/schemas.py (SLUG_MAX_LENGTH).
export const ORGANIZATION_SLUG_MAX_LENGTH = 64

// Source of truth: server/polar/config.py, keep in sync.
const BLOCKED_WORDS = [
  'porn',
  'porno',
  'pornography',
  'sex',
  'sexual',
  'sexy',
  'nsfw',
  'xxx',
  'hentai',
  'erotic',
  'erotica',
  'fetish',
  'nude',
  'nudes',
  'nudity',
  'onlyfans',
  'camgirl',
  'escort',
]

const BLOCKED_PATTERN = new RegExp(`\\b(${BLOCKED_WORDS.join('|')})\\b`, 'i')

export function containsBlockedWord(value: string): boolean {
  return BLOCKED_PATTERN.test(value)
}
