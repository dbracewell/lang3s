status: approved
approved_by: David Bracewell
approved_hash: ab2174e551218aedcb81fba3d065832670e6232bf88022d05ac9a15177aa6da6

# 213-project-pages Create, view and edit projects
Depends on: 209-search-criteria-builder, 210-find-similar, 211-project-api

## User story
As an analyst, I want to save the search I am looking at as a project, and find, change and delete my projects, so that I do not have to build the same search again.

## Context
Part of E13. The API is in 211. This story adds the pages `/projects` and `/projects/[id]`, and saving from `/search`. Choosing documents follows in 227.

The criteria of a project are edited on the search page, where they can be tried out. "Edit search" opens `/search` with the criteria of the project and the parameter `project=ID` in the URL. While it is there, the page offers to save the changes to that project.

Features may not import each other. Code that `search` and `projects` both need goes in `common`, or the route puts the components together.

## Acceptance criteria
- [ ] With at least one criterion, the search page has a button "Save as project". It asks for a name and an optional description, saves all criteria, and opens the new project.
- [ ] `/projects` lists the user's projects with name, description, number of criteria and time of the last change. It is in the "Explore" menu. Without projects, it explains what a project is and links to the search.
- [ ] `/projects/[id]` shows the name, the description and the criteria, each with its kind, its name or text, and whether it is required. A missing criterion is marked as not found. A project that does not exist shows a message and a link to the list.
- [ ] The user can change the name and the description, and can delete the project after confirming.
- [ ] "Edit search" opens the search as described above. "Save changes" replaces the criteria of the project and returns to it. Leaving without saving changes nothing. Reloading and the back button keep the search and the project that is edited.
- [ ] Buttons that a user has no permission for are not shown. A `user` can therefore open the pages, but not create a project.
- [ ] If saving fails, a message says so and the input is kept. A rejected criterion is named. Pressing a button twice creates only one project.
- [ ] Names, descriptions and criteria are never interpreted as HTML.
- [ ] All buttons and dialogs work with the keyboard and have accessible names.

## Out of scope
- Choosing documents (227), the active project (214) and sharing (219).
- Editing criteria on the page of the project.
- Copying or exporting a project.
- Any change to the APIs.
