const NOT_FOUND_MARKDOWN = `# Page not found

There is no page at this URL.

- [Homepage](/)
`

export function GET() {
  return new Response(NOT_FOUND_MARKDOWN, {
    status: 404,
    headers: {
      'Content-Type': 'text/markdown; charset=utf-8',
      Vary: 'Accept',
    },
  })
}
