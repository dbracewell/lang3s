status: approved
approved_by: David Bracewell
approved_hash: 2d0dd38c72ef38ad3682051464b775ca6e20c3a51046845a0d923799067d931e

# 037-html-markdown-text-extraction HTML and Markdown parsing keeps escaped text escaped and drops scripts
Depends on: none

## User story
As a Lang3s user loading HTML or Markdown documents, I want the extracted text to contain only the visible text, with HTML entities decoded exactly once, so that escaped markup never turns into live markup and script code never pollutes my extractions.

## Acceptance criteria
- [ ] Parsing HTML whose visible text is `&amp;lt;script&amp;gt;` gives the text `&lt;script&gt;`, not a literal opening script tag. The same holds for the Markdown parser.
- [ ] The contents of `script`, `style`, `noscript` and `template` elements are not in the extracted text.
- [ ] A `meta` tag named `title` or `urls` does not overwrite the parser's extracted `title` or `urls` in the result metadata.
- [ ] Plain text parsing still decodes HTML entities once, as it does today.
- [ ] Core tests cover each criterion above.

## Out of scope
- Rendering or sanitizing HTML for display (the frontend sanitizes on render).
- Support for new file formats.
