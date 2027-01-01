status: approved
approved_by: David Bracewell
approved_hash: 41e3a40811fe418b6caa77c3262034fc73a735fa8c2a83dc177f3f5aae700985

# 224-search-tabs-scrollbar Remove the vertical scrollbar from the search tabs
Depends on: 208-search-page

## User story
As an analyst, I want the tabs of the search page without a scrollbar next to them so that the page looks right and nothing suggests hidden content.

## Context
The tab bar on `/search` scrolls sideways on narrow screens. Browsers then also allow vertical scrolling. An invisible underline of the tabs component sticks out of the bar by 1 pixel, so systems that always show scrollbars show a vertical one.

This changes one CSS class. A test could only repeat that class, so the result is checked in a browser instead.

## Acceptance criteria
- [ ] The tab bar on `/search` has no vertical scrollbar and cannot be scrolled vertically, also when the system always shows scrollbars.
- [ ] If the tabs do not fit the width of the screen, the bar can still be scrolled sideways to all of them.

## Out of scope
- Changing the shared tabs component in `components/ui`, or other pages.
